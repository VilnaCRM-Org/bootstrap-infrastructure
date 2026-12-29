package server

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"net/http"
	"net/http/httptest"
	"reflect"
	"strings"
	"testing"
	"time"

	"github.com/VilnaCRM-Org/bootstrap-infrastructure/components/edge-waf/internal/waf"
)

const limit = 100

var hosts = []string{"api.vilnacrm.com"}

type stub struct {
	refused bool
	found   []waf.Match
	err     error
	got     []waf.Request
	hold    chan struct{}
}

func (s *stub) Inspect(r waf.Request) (bool, []waf.Match, error) {
	if s.hold != nil {
		s.hold <- struct{}{}
		<-s.hold
	}
	s.got = append(s.got, r)
	return s.refused, s.found, s.err
}

var sqli = []waf.Match{{Rule: 942100, Severity: "critical", Attack: "sqli", Parts: []string{"ARGS"}}}

func ask(t *testing.T, s http.Handler, body string, header map[string]string) *httptest.ResponseRecorder {
	t.Helper()
	r := httptest.NewRequest(http.MethodGet, "/", strings.NewReader(body))
	r.Header.Set("X-Forwarded-Method", "POST")
	r.Header.Set("X-Forwarded-Host", "API.vilnacrm.com:443")
	r.Header.Set("X-Forwarded-Uri", "/private?q=1")
	r.Header.Set("Cf-Ray", "0123456789abcdef-FRA")
	r.Header.Set("X-Forwarded-For", "203.0.113.7")
	for name, value := range header {
		r.Header.Set(name, value)
	}
	w := httptest.NewRecorder()
	s.ServeHTTP(w, r)
	return w
}

func lines(t *testing.T, out *bytes.Buffer) []map[string]any {
	t.Helper()
	var found []map[string]any
	for _, text := range strings.Split(strings.TrimSpace(out.String()), "\n") {
		var line map[string]any
		if err := json.Unmarshal([]byte(text), &line); err != nil {
			t.Fatalf("%v: %q", err, text)
		}
		delete(line, "time")
		found = append(found, line)
	}
	out.Reset()
	return found
}

func TestDetectPassesAndBlockRefuses(t *testing.T) {
	for mode, want := range map[Mode]int{Detect: http.StatusOK, Block: http.StatusForbidden} {
		var out bytes.Buffer
		engine := &stub{refused: true, found: sqli}
		answer := ask(t, New(mode, limit, hosts, engine, &out), "body secret", nil)
		if answer.Code != want {
			t.Errorf("%s: got %d, want %d", mode, answer.Code, want)
		}
		got := engine.got[0]
		if got.Method != "POST" || got.URI != "/private?q=1" || string(got.Body) != "body secret" {
			t.Errorf("inspected %+v", got)
		}
		wanted := map[string]any{
			"event": "waf_finding", "mode": string(mode), "host": "api.vilnacrm.com", "method": "POST",
			"trace_id": "0123456789abcdef-FRA", "would_block": true, "blocked": mode == Block,
			"matches": []any{map[string]any{"rule": 942100.0, "severity": "critical", "attack": "sqli", "parts": []any{"ARGS"}}},
		}
		if line := lines(t, &out)[0]; !reflect.DeepEqual(line, wanted) {
			t.Errorf("%s: line %v", mode, line)
		}
	}
}

func TestMatchBelowTheThresholdPassesInEveryMode(t *testing.T) {
	var out bytes.Buffer
	if code := ask(t, New(Block, limit, hosts, &stub{found: sqli}, &out), "", nil).Code; code != http.StatusOK {
		t.Errorf("got %d", code)
	}
	if line := lines(t, &out)[0]; line["would_block"] != false || line["blocked"] != false {
		t.Errorf("line %v", line)
	}
}

func TestOnlyKnownFormsReachTheLog(t *testing.T) {
	var out bytes.Buffer
	for _, host := range []string{"jane@example.com", "203.0.113.9", "jane.doe.api.vilnacrm.com", ""} {
		ask(t, New(Detect, limit, hosts, &stub{refused: true, found: sqli}, &out), "", map[string]string{
			"X-Forwarded-Host": host, "X-Forwarded-Method": "JANE", "Cf-Ray": "jane",
		})
		line := lines(t, &out)[0]
		if line["host"] != "other" || line["trace_id"] != nil || line["method"] != "other" {
			t.Errorf("line %v", line)
		}
	}
}

func TestWhatCannotBeInspectedPasses(t *testing.T) {
	var out bytes.Buffer
	refusing := &stub{refused: true, found: sqli}
	s := New(Block, limit, hosts, refusing, &out)
	if code := ask(t, s, strings.Repeat("x", limit+1), nil).Code; code != http.StatusOK {
		t.Errorf("long body: %d", code)
	}
	if code := ask(t, s, "", map[string]string{"X-Forwarded-Uri": ""}).Code; code != http.StatusOK {
		t.Errorf("no address: %d", code)
	}
	if len(refusing.got) != 0 {
		t.Errorf("inspected %v", refusing.got)
	}
	refusing.err = errors.New("broken")
	if code := ask(t, s, "", nil).Code; code != http.StatusOK {
		t.Errorf("error: %d", code)
	}
	if code := ask(t, New(Block, limit, hosts, &stub{}, &out), strings.Repeat("x", limit), nil).Code; code != http.StatusOK {
		t.Errorf("body at the limit: %d", code)
	}
	s.Report()
	if line := lines(t, &out)[0]; line["skipped"] != 3.0 || line["inspected"] != 0.0 {
		t.Errorf("summary %v", line)
	}
}

// Traefik has let the request pass by then, so the line must not say that it was blocked.
func TestALateAnswerIsNoBlock(t *testing.T) {
	var out bytes.Buffer
	ctx, giveUp := context.WithCancel(context.Background())
	engine := &stub{refused: true, found: sqli, hold: make(chan struct{})}
	s := New(Block, limit, hosts, engine, &out)
	r := httptest.NewRequestWithContext(ctx, http.MethodGet, "/", nil)
	r.Header.Set("X-Forwarded-Uri", "/")
	done := make(chan struct{})
	go func() { s.ServeHTTP(httptest.NewRecorder(), r); close(done) }()
	<-engine.hold
	giveUp()
	engine.hold <- struct{}{}
	<-done
	s.Report()
	found := lines(t, &out)
	if line := found[0]; line["would_block"] != true || line["blocked"] != false {
		t.Errorf("line %v", line)
	}
	if line := found[1]; line["late"] != 1.0 || line["blocked"] != 0.0 || line["would_block"] != 1.0 {
		t.Errorf("summary %v", line)
	}
}

func TestWaitsForAPlaceButNotForLong(t *testing.T) {
	var out bytes.Buffer
	s := New(Block, limit, hosts, &stub{refused: true, found: sqli}, &out)
	for range atOnce {
		s.free <- struct{}{}
	}
	start := time.Now()
	if code := ask(t, s, "", nil).Code; code != http.StatusOK {
		t.Errorf("no place: %d", code)
	}
	if took := time.Since(start); took < longestWait {
		t.Errorf("waited only %s", took)
	}
	done := make(chan int)
	go func() { done <- ask(t, s, "", nil).Code }()
	<-s.free
	if code := <-done; code != http.StatusForbidden {
		t.Errorf("with a free place: %d", code)
	}
	if len(s.free) != atOnce-1 || len(s.queue) != 0 {
		t.Errorf("%d places and %d of the queue are taken", len(s.free), len(s.queue))
	}
	for range inQueue {
		s.queue <- struct{}{}
	}
	if code := ask(t, s, "", nil).Code; code != http.StatusOK {
		t.Errorf("full queue: %d", code)
	}
	s.Report()
	found := lines(t, &out)
	if line := found[len(found)-1]; line["skipped"] != 2.0 || line["inspected"] != 1.0 {
		t.Errorf("summary %v", line)
	}
}

func TestSummaryAndLimitOfLines(t *testing.T) {
	var out bytes.Buffer
	engine := &stub{refused: true, found: sqli}
	s := New(Block, limit, hosts, engine, &out)
	for range linesPerInterval + 5 {
		ask(t, s, "", nil)
	}
	engine.refused, engine.found = false, nil
	ask(t, s, "", nil)
	if got := len(lines(t, &out)); got != linesPerInterval {
		t.Errorf("%d lines", got)
	}
	s.Report()
	all := float64(linesPerInterval + 5)
	line := lines(t, &out)[0]
	for name, want := range map[string]any{
		"event": "waf_summary", "mode": "block", "inspected": all + 1, "findings": all,
		"would_block": all, "blocked": all, "unlogged": 5.0, "skipped": 0.0,
	} {
		if line[name] != want {
			t.Errorf("%s: got %v, want %v", name, line[name], want)
		}
	}
	s.Report()
	if line := lines(t, &out)[0]; line["inspected"] != 0.0 || line["unlogged"] != 0.0 {
		t.Errorf("the numbers stay: %v", line)
	}
	engine.refused, engine.found = true, sqli
	ask(t, s, "", nil)
	if out.Len() == 0 {
		t.Error("no line in the next interval")
	}
}
