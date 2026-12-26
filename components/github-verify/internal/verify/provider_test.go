package verify

import (
	"bytes"
	"encoding/json"
	"fmt"
	"log/slog"
	"net/http"
	"strings"
	"sync"
	"testing"
	"time"

	"github.com/argoproj/argo-rollouts/pkg/apis/rollouts/v1alpha1"
	metav1 "k8s.io/apimachinery/pkg/apis/meta/v1"

	"github.com/VilnaCRM-Org/bootstrap-infrastructure/components/github-verify/internal/contract"
	"github.com/VilnaCRM-Org/bootstrap-infrastructure/components/github-verify/internal/github"
	"github.com/VilnaCRM-Org/bootstrap-infrastructure/components/github-verify/internal/stub"
)

const (
	repository = "VilnaCRM-Org/website"

	running      = v1alpha1.AnalysisPhaseRunning
	successful   = v1alpha1.AnalysisPhaseSuccessful
	failed       = v1alpha1.AnalysisPhaseFailed
	inconclusive = v1alpha1.AnalysisPhaseInconclusive
)

type clock struct {
	mu  sync.Mutex
	at  time.Time
	out bytes.Buffer
}

func (c *clock) now() time.Time {
	c.mu.Lock()
	defer c.mu.Unlock()
	return c.at
}

func (c *clock) add(d time.Duration) {
	c.mu.Lock()
	defer c.mu.Unlock()
	c.at = c.at.Add(d)
}

// Write collects the log.
func (c *clock) Write(b []byte) (int, error) {
	c.mu.Lock()
	defer c.mu.Unlock()
	return c.out.Write(b)
}

type scene struct {
	t           *testing.T
	clock       *clock
	hub         *stub.GitHub
	credentials string
	key         string
	seen        []v1alpha1.Measurement
}

func newScene(t *testing.T) *scene {
	t.Helper()
	c := &clock{at: time.Date(2027, 1, 11, 9, 0, 0, 0, time.UTC)}
	s := &scene{t: t, clock: c, hub: stub.New(t, c.now)}
	s.credentials, s.key = stub.Credentials(t)
	t.Cleanup(s.noSecrets)
	return s
}

// noSecrets runs after every test: nothing secret in the log and the measurements.
func (s *scene) noSecrets() {
	text := s.clock.out.String()
	for _, m := range s.seen {
		data, err := json.Marshal(m)
		if err != nil {
			s.t.Error(err)
		}
		text += string(data)
	}
	secrets := []string{stub.Token, "Bearer", "PRIVATE KEY", strings.Split(s.key, "\n")[1]}
	for _, request := range s.hub.Requests("/access_tokens") {
		secrets = append(secrets, strings.TrimPrefix(request.Authorization, "Bearer "))
	}
	for _, secret := range secrets {
		if strings.Contains(text, secret) {
			s.t.Errorf("a secret is in the output: %.12s...", secret)
		}
	}
}

// provider is one process of the plugin; a second call is a restart.
func (s *scene) provider() *Provider {
	s.t.Helper()
	client := github.New(s.hub.URL, s.credentials, s.clock.now, func(time.Duration) {})
	p, err := New(client, []string{repository}, s.clock.now, slog.New(slog.NewJSONHandler(s.clock, nil)))
	if err != nil {
		s.t.Fatal(err)
	}
	return p
}

func config(changes ...string) map[string]any {
	c := map[string]any{
		"repository": repository, "targetHost": "vilnacrmtest.com", "shadowTokenSecret": "SHADOW_TOKEN",
		"imageDigest": "sha256:" + strings.Repeat("a", 64), "rollout": "website", "profile": "test",
	}
	for i := 0; i+1 < len(changes); i += 2 {
		c[changes[i]] = changes[i+1]
	}
	return c
}

func metric(c map[string]any) v1alpha1.Metric {
	data, err := json.Marshal(c)
	if err != nil {
		panic(err)
	}
	return v1alpha1.Metric{
		Name:     "github-verify",
		Provider: v1alpha1.MetricProvider{Plugin: map[string]json.RawMessage{contract.PluginName: data}},
	}
}

func (s *scene) expect(m v1alpha1.Measurement, phase v1alpha1.AnalysisPhase, message string) {
	s.t.Helper()
	s.seen = append(s.seen, m)
	if m.Phase != phase || !strings.Contains(m.Message, message) {
		s.t.Fatalf("got %s %q, want %s %q", m.Phase, m.Message, phase, message)
	}
	if (m.FinishedAt != nil) != phase.Completed() || (m.ResumeAt != nil) == phase.Completed() {
		s.t.Fatalf("%s has finishedAt %v and resumeAt %v", phase, m.FinishedAt, m.ResumeAt)
	}
}

// started returns a measurement whose run is known.
func (s *scene) started(p *Provider) v1alpha1.Measurement {
	s.t.Helper()
	m := s.dispatched(p)
	m = p.Resume(nil, metric(config()), m)
	s.expect(m, running, "queued")
	return m
}

func (s *scene) dispatched(p *Provider) v1alpha1.Measurement {
	s.t.Helper()
	m := p.Run(nil, metric(config()))
	s.expect(m, running, "waiting for the dispatch")
	if n := len(s.hub.Requests("")); n != 0 {
		s.t.Fatalf("Run sent %d requests before the id was saved", n)
	}
	m = p.Resume(nil, metric(config()), m)
	s.expect(m, running, "dispatched")
	return m
}

func (s *scene) dispatches(want int) {
	s.t.Helper()
	if got := len(s.hub.Requests("/dispatches")); got != want {
		s.t.Fatalf("%d dispatches, want %d", got, want)
	}
}

func id(m v1alpha1.Measurement) string { return m.Metadata[contract.MetaCorrelationID] }

func TestSuccess(t *testing.T) {
	s := newScene(t)
	p := s.provider()
	m := s.started(p)
	s.hub.Set(id(m), "in_progress", "")
	m = p.Resume(nil, metric(config()), m)
	s.expect(m, running, "in_progress")
	s.hub.Set(id(m), "completed", "success")
	m = p.Resume(nil, metric(config()), m)
	s.expect(m, successful, "")
	if got := m.Metadata[contract.MetaRunURL]; got != "https://github.com/VilnaCRM-Org/website/actions/runs/1" {
		t.Fatalf("run URL %q", got)
	}
	s.dispatches(1)
}

func TestTheDispatchIsTheOnlyWriteAndHasTheContract(t *testing.T) {
	s := newScene(t)
	m := s.started(s.provider())
	writes := s.hub.Writes()
	want := []string{
		"POST /app/installations/67890/access_tokens",
		"POST /repos/VilnaCRM-Org/website/actions/workflows/deployed-verify.yml/dispatches",
	}
	if fmt.Sprint(writes) != fmt.Sprint(want) {
		t.Fatalf("writes %v", writes)
	}
	got, _ := json.Marshal(s.hub.Requests("/dispatches")[0].Body)
	expected, _ := json.Marshal(map[string]any{"ref": "refs/heads/main", "inputs": map[string]string{
		"target_host": "vilnacrmtest.com", "shadow_token_secret": "SHADOW_TOKEN",
		"image_digest": "sha256:" + strings.Repeat("a", 64), "rollout": "website",
		"profile": "test", "correlation_id": id(m),
	}})
	if string(got) != string(expected) {
		t.Fatalf("dispatch %s", got)
	}
	body := s.hub.Requests("/access_tokens")[0].Body
	if fmt.Sprint(body) != "map[permissions:map[actions:write] repositories:[website]]" {
		t.Fatalf("token request %v", body)
	}
}

func TestEveryOtherConclusionFails(t *testing.T) {
	for _, conclusion := range []string{
		"failure", "cancelled", "timed_out", "startup_failure", "action_required", "neutral", "skipped", "stale",
	} {
		t.Run(conclusion, func(t *testing.T) {
			s := newScene(t)
			p := s.provider()
			m := s.started(p)
			s.hub.Set(id(m), "completed", conclusion)
			s.expect(p.Resume(nil, metric(config()), m), failed, conclusion)
		})
	}
}

func TestDeadline(t *testing.T) {
	t.Run("run in progress", func(t *testing.T) {
		s := newScene(t)
		p := s.provider()
		m := s.started(p)
		s.clock.add(defaultDeadline - time.Second)
		m = p.Resume(nil, metric(config()), m)
		s.expect(m, running, "")
		s.clock.add(time.Second)
		s.expect(p.Resume(nil, metric(config()), m), failed, "deadline missed")
	})
	t.Run("run never visible", func(t *testing.T) {
		s := newScene(t)
		s.hub.Hide(true)
		p := s.provider()
		m := p.Resume(nil, metric(config()), s.dispatched(p))
		s.expect(m, running, "not visible")
		s.clock.add(defaultDeadline)
		s.expect(p.Resume(nil, metric(config()), m), failed, "deadline missed")
	})
	t.Run("late success", func(t *testing.T) {
		s := newScene(t)
		p := s.provider()
		m := s.started(p)
		s.clock.add(defaultDeadline + time.Second)
		s.hub.Set(id(m), "completed", "success")
		s.expect(p.Resume(nil, metric(config()), m), failed, "after its deadline")
	})
	t.Run("success that is read late", func(t *testing.T) {
		s := newScene(t)
		p := s.provider()
		m := s.started(p)
		s.hub.Set(id(m), "completed", "success")
		s.clock.add(2 * defaultDeadline)
		s.expect(p.Resume(nil, metric(config()), m), successful, "")
	})
	t.Run("own deadline", func(t *testing.T) {
		s := newScene(t)
		p := s.provider()
		own := metric(config("deadline", "5m"))
		m := p.Resume(nil, own, p.Run(nil, own))
		m = p.Resume(nil, own, m)
		s.clock.add(5 * time.Minute)
		s.expect(p.Resume(nil, own, m), failed, "deadline missed")
	})
}

func answer(suffix string, code int, header, body string) func(http.ResponseWriter, *http.Request) bool {
	return func(w http.ResponseWriter, r *http.Request) bool {
		if !strings.HasSuffix(r.URL.Path, suffix) {
			return false
		}
		if name, value, ok := strings.Cut(header, "="); ok {
			w.Header().Set(name, value)
		}
		w.WriteHeader(code)
		// GitHub could repeat a credential in an error.
		_, _ = fmt.Fprint(w, body, r.Header.Get("Authorization"))
		return true
	}
}

func TestARefusedDispatchIsInconclusiveAndNotRepeated(t *testing.T) {
	for name, c := range map[string]struct {
		suffix, header string
		code           int
		message        string
		dispatches     int
	}{
		"no permission":  {"/dispatches", "", 403, "refused the dispatch (HTTP 403)", 1},
		"no such input":  {"/dispatches", "", 422, "refused the dispatch (HTTP 422)", 1},
		"server error":   {"/dispatches", "", 502, "refused the dispatch (HTTP 502)", 1},
		"moved":          {"/dispatches", "Location=/elsewhere", 307, "refused the dispatch (HTTP 307)", 1},
		"rate limit":     {"/dispatches", "X-RateLimit-Remaining=0", 403, "rate limit", 1},
		"second limit":   {"/dispatches", "Retry-After=60", 403, "rate limit", 1},
		"429":            {"/dispatches", "", 429, "rate limit", 1},
		"token refused":  {"/access_tokens", "", 401, "refused the App token (HTTP 401)", 0},
		"token not JSON": {"/access_tokens", "", 201, "not understood", 0},
	} {
		t.Run(name, func(t *testing.T) {
			s := newScene(t)
			s.hub.Override(answer(c.suffix, c.code, c.header, "no "))
			p := s.provider()
			first := p.Run(nil, metric(config()))
			s.expect(p.Resume(nil, metric(config()), first), inconclusive, c.message)
			// The controller may read an old copy of the status and ask again.
			s.hub.Override(nil)
			s.expect(p.Resume(nil, metric(config()), first), inconclusive, c.message)
			s.dispatches(c.dispatches)
		})
	}
}

func TestOutage(t *testing.T) {
	t.Run("before the dispatch", func(t *testing.T) {
		s := newScene(t)
		s.hub.Close()
		p := s.provider()
		s.expect(p.Resume(nil, metric(config()), p.Run(nil, metric(config()))), inconclusive, "unreachable")
	})
	t.Run("while the run is looked up", func(t *testing.T) {
		s := newScene(t)
		p := s.provider()
		m := s.dispatched(p)
		s.hub.Close()
		s.expect(p.Resume(nil, metric(config()), m), inconclusive, "unreachable")
	})
	t.Run("while the run is polled", func(t *testing.T) {
		s := newScene(t)
		p := s.provider()
		m := s.started(p)
		s.hub.Close()
		m = p.Resume(nil, metric(config()), m)
		s.expect(m, inconclusive, "unreachable")
		if m.Metadata[contract.MetaRunURL] == "" {
			t.Fatal("the run URL is lost")
		}
	})
}

func TestAPollErrorIsInconclusive(t *testing.T) {
	good := `"display_title":"x","updated_at":"2027-01-11T09:00:00Z"`
	for name, c := range map[string]struct {
		code          int
		body, message string
	}{
		"server error":          {500, "", "HTTP 500"},
		"not found":             {404, "", "HTTP 404"},
		"not JSON":              {200, "<html>", "not understood"},
		"wrong type":            {200, `{"id":"1"}`, "not understood"},
		"unknown status":        {200, `{"id":1,"status":"odd",` + good + `}`, "not understood"},
		"no conclusion":         {200, `{"id":1,"status":"completed",` + good + `}`, "not understood"},
		"conclusion while open": {200, `{"id":1,"status":"queued","conclusion":"success",` + good + `}`, "not understood"},
		"another run":           {200, `{"id":1,"status":"completed","conclusion":"success",` + good + `}`, "another workflow run"},
	} {
		t.Run(name, func(t *testing.T) {
			s := newScene(t)
			p := s.provider()
			m := s.started(p)
			s.hub.Override(func(w http.ResponseWriter, _ *http.Request) bool {
				w.WriteHeader(c.code)
				_, _ = fmt.Fprint(w, c.body)
				return true
			})
			s.expect(p.Resume(nil, metric(config()), m), inconclusive, c.message)
		})
	}
	t.Run("list without runs", func(t *testing.T) {
		s := newScene(t)
		p := s.provider()
		m := s.dispatched(p)
		s.hub.Override(func(w http.ResponseWriter, _ *http.Request) bool {
			_, _ = fmt.Fprint(w, `{"message":"odd"}`)
			return true
		})
		s.expect(p.Resume(nil, metric(config()), m), inconclusive, "not understood")
	})
}

func TestOneServerErrorOfAPollIsRepeated(t *testing.T) {
	s := newScene(t)
	p := s.provider()
	m := s.started(p)
	calls := 0
	s.hub.Override(func(w http.ResponseWriter, _ *http.Request) bool {
		if calls++; calls > 2 {
			return false
		}
		w.WriteHeader(http.StatusBadGateway)
		return true
	})
	s.expect(p.Resume(nil, metric(config()), m), running, "queued")
}

func TestARestartNeverDispatchesAgain(t *testing.T) {
	t.Run("after the dispatch was saved", func(t *testing.T) {
		s := newScene(t)
		m := s.dispatched(s.provider())
		m = s.provider().Resume(nil, metric(config()), m)
		s.expect(m, running, "queued")
		s.dispatches(1)
	})
	t.Run("before the dispatch was saved", func(t *testing.T) {
		s := newScene(t)
		s.hub.Hide(true)
		old := s.provider()
		saved := old.Run(nil, metric(config()))
		old.Resume(nil, metric(config()), saved)
		next := s.provider()
		m := next.Resume(nil, metric(config()), saved)
		s.expect(m, running, "not visible")
		s.hub.Hide(false)
		s.expect(next.Resume(nil, metric(config()), m), running, "queued")
		s.dispatches(1)
	})
	t.Run("before the dispatch", func(t *testing.T) {
		s := newScene(t)
		saved := s.provider().Run(nil, metric(config()))
		next := s.provider()
		m := next.Resume(nil, metric(config()), saved)
		s.expect(m, running, "not visible")
		s.clock.add(visibleAfter + time.Second)
		s.expect(next.Resume(nil, metric(config()), m), inconclusive, "restarted")
		s.dispatches(0)
	})
	t.Run("the status was not saved after the dispatch", func(t *testing.T) {
		s := newScene(t)
		p := s.provider()
		saved := p.Run(nil, metric(config()))
		p.Resume(nil, metric(config()), saved)
		s.expect(p.Resume(nil, metric(config()), saved), running, "queued")
		s.dispatches(1)
	})
}

func TestConcurrentRunsKeepTheirOwnResults(t *testing.T) {
	s := newScene(t)
	p := s.provider()
	conclusions := []string{"success", "failure", "success", "cancelled"}
	results := make([]v1alpha1.Measurement, len(conclusions))
	var wait sync.WaitGroup
	for i, conclusion := range conclusions {
		wait.Go(func() {
			m := p.Run(nil, metric(config()))
			m = p.Resume(nil, metric(config()), m)
			m = p.Resume(nil, metric(config()), m)
			s.hub.Set(id(m), "completed", conclusion)
			results[i] = p.Resume(nil, metric(config()), m)
		})
	}
	wait.Wait()
	urls := map[string]bool{}
	for i, m := range results {
		want := failed
		if conclusions[i] == "success" {
			want = successful
		}
		s.expect(m, want, "")
		urls[m.Metadata[contract.MetaRunURL]] = true
	}
	if len(urls) != len(conclusions) {
		t.Fatalf("runs are shared: %v", urls)
	}
	s.dispatches(len(conclusions))
	if n := len(s.hub.Requests("/access_tokens")); n != 1 {
		t.Fatalf("%d tokens for one repository", n)
	}
}

func TestTheRunIsFoundOnALaterPage(t *testing.T) {
	s := newScene(t)
	for i := range 150 {
		s.hub.Add(fmt.Sprintf("other %d", i))
	}
	s.started(s.provider())
}

func TestTwoRunsWithOneIDAreInconclusive(t *testing.T) {
	s := newScene(t)
	p := s.provider()
	m := s.dispatched(p)
	s.hub.Add("copy of " + id(m))
	s.expect(p.Resume(nil, metric(config()), m), inconclusive, "more than one")
}

func TestARunOfAnotherBranchOrEventIsNotTheRun(t *testing.T) {
	s := newScene(t)
	p := s.provider()
	m := s.dispatched(p)
	s.hub.AddFrom("copy of "+id(m), "attack", "workflow_dispatch")
	s.hub.AddFrom("copy of "+id(m), "main", "push")
	m = p.Resume(nil, metric(config()), m)
	if m.Metadata[contract.MetaRunID] != "1" {
		t.Fatalf("the run is %q", m.Metadata[contract.MetaRunID])
	}
}

func TestAnExpiredTokenIsReplaced(t *testing.T) {
	s := newScene(t)
	p := s.provider()
	long := metric(config("deadline", "3h"))
	m := p.Resume(nil, long, p.Run(nil, long))
	s.clock.add(56 * time.Minute)
	s.expect(p.Resume(nil, long, m), running, "queued")
	if n := len(s.hub.Requests("/access_tokens")); n != 2 {
		t.Fatalf("%d tokens", n)
	}
}

func TestABadAnalysisIsInconclusiveAndSendsNothing(t *testing.T) {
	for name, c := range map[string]struct {
		config  map[string]any
		message string
	}{
		"foreign repository": {config("repository", "VilnaCRM-Org/bootstrap-infrastructure"), "does not allow"},
		"path in repository": {config("repository", repository+"/../crm"), "does not allow"},
		"host with path":     {config("targetHost", "a.com/x"), "targetHost"},
		"secret name":        {config("shadowTokenSecret", "a b"), "shadowTokenSecret"},
		"digest":             {config("imageDigest", "latest"), "imageDigest"},
		"rollout":            {config("rollout", ""), "rollout"},
		"profile":            {config("profile", "dev"), "profile"},
		"no duration":        {config("deadline", "soon"), "deadline"},
		"too long":           {config("deadline", "4h"), "deadline"},
		"too short":          {config("deadline", "1s"), "deadline"},
		"own workflow":       {config("workflow", "promote.yml"), "no valid configuration"},
	} {
		t.Run(name, func(t *testing.T) {
			s := newScene(t)
			p := s.provider()
			s.expect(p.Run(nil, metric(c.config)), inconclusive, c.message)
			m := p.Run(nil, metric(config()))
			s.expect(p.Resume(nil, metric(c.config), m), inconclusive, c.message)
			if n := len(s.hub.Requests("")); n != 0 {
				t.Fatalf("%d requests", n)
			}
		})
	}
	s := newScene(t)
	s.expect(s.provider().Run(nil, v1alpha1.Metric{}), inconclusive, "no valid configuration")
}

func TestABadMeasurementIsInconclusive(t *testing.T) {
	s := newScene(t)
	p := s.provider()
	now := metav1.NewTime(s.clock.now())
	for _, m := range []v1alpha1.Measurement{
		{},
		{StartedAt: &now, Metadata: map[string]string{contract.MetaCorrelationID: "x"}},
	} {
		s.expect(p.Resume(nil, metric(config()), m), inconclusive, "no valid correlation id")
	}
	m := p.Run(nil, metric(config()))
	m.Metadata[contract.MetaRunID] = "1/../2"
	s.expect(p.Resume(nil, metric(config()), m), inconclusive, "no valid run number")
}

func TestTerminateIsNoSuccessAndSendsNothing(t *testing.T) {
	s := newScene(t)
	p := s.provider()
	m := s.started(p)
	before := len(s.hub.Requests(""))
	s.expect(p.Terminate(nil, metric(config()), m), inconclusive, "terminated")
	if len(s.hub.Requests("")) != before {
		t.Fatal("Terminate called GitHub")
	}
}

func TestBadCredentialsAreInconclusiveAndNotShown(t *testing.T) {
	for file, text := range map[string]string{
		contract.FileAppID:          "secret-looking-text",
		contract.FileInstallationID: "",
		contract.FilePrivateKey:     "-----BEGIN PRIVATE KEY-----\nc2VjcmV0\n-----END PRIVATE KEY-----\n",
	} {
		t.Run(file, func(t *testing.T) {
			s := newScene(t)
			stub.Write(t, s.credentials, file, text)
			p := s.provider()
			m := p.Resume(nil, metric(config()), p.Run(nil, metric(config())))
			s.expect(m, inconclusive, "the credential file "+file)
			if strings.Contains(m.Message, "secret-looking") || strings.Contains(m.Message, "c2Vj") {
				t.Fatal(m.Message)
			}
		})
	}
}

func TestThePlatformMustAllowARepository(t *testing.T) {
	for _, allowed := range [][]string{nil, {"website"}, {"VilnaCRM-Org/*"}, {"VilnaCRM-Org/.."}} {
		if _, err := New(nil, allowed, time.Now, slog.Default()); err == nil {
			t.Errorf("%v is accepted", allowed)
		}
	}
}

func TestThePartsWithoutWork(t *testing.T) {
	p := newScene(t).provider()
	if p.InitPlugin().HasError() || p.GarbageCollect(nil, v1alpha1.Metric{}, 1).HasError() ||
		p.Type() != "github-verify" || len(p.GetMetadata(v1alpha1.Metric{})) != 0 {
		t.Fatal("unexpected answer")
	}
}
