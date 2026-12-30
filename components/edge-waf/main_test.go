package main

import (
	"bytes"
	"context"
	"io"
	"net"
	"net/http"
	"strings"
	"testing"
	"time"

	"github.com/VilnaCRM-Org/bootstrap-infrastructure/components/edge-waf/internal/server"
)

func TestRunRefusesWrongFlags(t *testing.T) {
	for _, args := range [][]string{{"--mode", "off"}, {"--max-body", "0"}, {"extra"}, {"--unknown"}, {"--listen", "nowhere"}} {
		if err := run(context.Background(), args, &bytes.Buffer{}); err == nil {
			t.Errorf("%v is accepted", args)
		}
	}
}

func get(t *testing.T, url, uri string) int {
	t.Helper()
	request, err := http.NewRequest(http.MethodGet, url, nil)
	if err != nil {
		t.Fatal(err)
	}
	request.Header.Set("X-Forwarded-Uri", uri)
	request.Header.Set("X-Forwarded-Method", "GET")
	request.Header.Set("X-Forwarded-Host", "app.example.test")
	for range 100 {
		answer, err := http.DefaultClient.Do(request)
		if err == nil {
			answer.Body.Close()
			return answer.StatusCode
		}
		time.Sleep(50 * time.Millisecond)
	}
	t.Fatalf("%s does not answer", url)
	return 0
}

func TestInspectsUntilItIsStopped(t *testing.T) {
	socket, err := net.Listen("tcp", "127.0.0.1:0")
	if err != nil {
		t.Fatal(err)
	}
	address := socket.Addr().String()
	socket.Close()
	for mode, want := range map[string]int{"detect": http.StatusOK, "block": http.StatusForbidden} {
		ctx, stop := context.WithCancel(context.Background())
		var out bytes.Buffer
		done := make(chan error)
		go func() {
			done <- run(ctx, []string{"--listen", address, "--mode", mode, "--hosts", "app.example.test"}, &out)
		}()
		if code := get(t, "http://"+address+"/healthz", ""); code != http.StatusOK {
			t.Errorf("health: %d", code)
		}
		if code := get(t, "http://"+address+"/inspect", "/?id=1%27%20OR%20%271%27%3D%271"); code != want {
			t.Errorf("%s: %d, want %d", mode, code, want)
		}
		if code := get(t, "http://"+address+"/inspect", "/"); code != http.StatusOK {
			t.Errorf("%s: a normal request gets %d", mode, code)
		}
		stop()
		if err := <-done; err != nil {
			t.Error(err)
		}
		for _, text := range []string{`"event":"waf_finding"`, `"rule":942100`, `"host":"app.example.test"`, `"event":"waf_summary"`, `"inspected":2`} {
			if !strings.Contains(out.String(), text) {
				t.Errorf("%s: no %s in %s", mode, text, out.String())
			}
		}
	}
}

func TestAnUnusedConnectionDoesNotMakeTheEndAFailure(t *testing.T) {
	socket, err := net.Listen("tcp", "127.0.0.1:0")
	if err != nil {
		t.Fatal(err)
	}
	ctx, stop := context.WithCancel(context.Background())
	done := make(chan error)
	go func() { done <- serve(ctx, socket, server.New(server.Detect, 1, nil, nil, io.Discard)) }()
	unused, err := net.Dial("tcp", socket.Addr().String())
	if err != nil {
		t.Fatal(err)
	}
	defer unused.Close()
	if code := get(t, "http://"+socket.Addr().String()+"/healthz", ""); code != http.StatusOK {
		t.Errorf("health: %d", code)
	}
	stop()
	if err := <-done; err != nil {
		t.Error(err)
	}
}
