// Package stub is a GitHub API for the tests.
package stub

import (
	"crypto/rand"
	"crypto/rsa"
	"crypto/x509"
	"encoding/json"
	"encoding/pem"
	"fmt"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"strings"
	"sync"
	"testing"
	"time"

	"github.com/VilnaCRM-Org/bootstrap-infrastructure/components/github-verify/internal/contract"
)

// Token is the installation token that the stub gives out.
const Token = "ghs_stubInstallationToken"

// Request is what the stub has received.
type Request struct {
	Method, Path, Authorization string
	Body                        map[string]any
}

// Run is a workflow run as GitHub sends it.
type Run struct {
	ID         int64     `json:"id"`
	Title      string    `json:"display_title"`
	Branch     string    `json:"head_branch"`
	Event      string    `json:"event"`
	Status     string    `json:"status"`
	Conclusion *string   `json:"conclusion"`
	UpdatedAt  time.Time `json:"updated_at"`
}

// GitHub is the stub. A test sets Override to answer a request itself.
type GitHub struct {
	*httptest.Server

	mu       sync.Mutex
	requests []Request
	runs     []*Run
	hidden   bool
	override func(http.ResponseWriter, *http.Request) bool
	now      func() time.Time
}

// New starts a stub that shows a run for every dispatch.
func New(t testing.TB, now func() time.Time) *GitHub {
	t.Helper()
	g := &GitHub{now: now}
	g.Server = httptest.NewServer(http.HandlerFunc(g.serve))
	t.Cleanup(g.Close)
	return g
}

// Override answers the requests for which f returns true.
func (g *GitHub) Override(f func(http.ResponseWriter, *http.Request) bool) {
	g.mu.Lock()
	defer g.mu.Unlock()
	g.override = f
}

// Hide keeps the runs out of the list, as GitHub does for some seconds.
func (g *GitHub) Hide(hidden bool) {
	g.mu.Lock()
	defer g.mu.Unlock()
	g.hidden = hidden
}

// Add puts a run in the list without a dispatch.
func (g *GitHub) Add(title string) { g.AddFrom(title, "main", "workflow_dispatch") }

// AddFrom puts a run of any branch and event in the list.
func (g *GitHub) AddFrom(title, branch, event string) {
	g.mu.Lock()
	defer g.mu.Unlock()
	g.add(title, branch, event)
}

func (g *GitHub) add(title, branch, event string) {
	g.runs = append(g.runs, &Run{
		ID: int64(len(g.runs) + 1), Title: title, Branch: branch, Event: event,
		Status: "queued", UpdatedAt: g.now(),
	})
}

// Set changes the run that has the id in its name.
func (g *GitHub) Set(id, status, conclusion string) {
	g.mu.Lock()
	defer g.mu.Unlock()
	for _, run := range g.runs {
		if strings.Contains(run.Title, id) {
			run.Status, run.Conclusion, run.UpdatedAt = status, nil, g.now()
			if conclusion != "" {
				run.Conclusion = &conclusion
			}
		}
	}
}

// Requests returns the requests whose path ends with suffix.
func (g *GitHub) Requests(suffix string) []Request {
	g.mu.Lock()
	defer g.mu.Unlock()
	var found []Request
	for _, request := range g.requests {
		if strings.HasSuffix(request.Path, suffix) {
			found = append(found, request)
		}
	}
	return found
}

// Writes returns every request that is not a GET.
func (g *GitHub) Writes() []string {
	g.mu.Lock()
	defer g.mu.Unlock()
	var found []string
	for _, request := range g.requests {
		if request.Method != http.MethodGet {
			found = append(found, request.Method+" "+request.Path)
		}
	}
	return found
}

func (g *GitHub) serve(w http.ResponseWriter, r *http.Request) {
	g.mu.Lock()
	defer g.mu.Unlock()
	got := Request{Method: r.Method, Path: r.URL.Path, Authorization: r.Header.Get("Authorization")}
	_ = json.NewDecoder(r.Body).Decode(&got.Body)
	g.requests = append(g.requests, got)
	if g.override != nil && g.override(w, r) {
		return
	}
	if strings.HasPrefix(r.URL.Path, "/app/") {
		reply(w, http.StatusCreated, map[string]any{"token": Token, "expires_at": g.now().Add(time.Hour)})
		return
	}
	if got.Authorization != "Bearer "+Token {
		reply(w, http.StatusUnauthorized, map[string]string{"message": "Bad credentials " + got.Authorization})
		return
	}
	runs := []*Run{}
	if !g.hidden {
		runs = append(runs, g.runs...)
	}
	switch {
	case strings.HasSuffix(r.URL.Path, "/dispatches"):
		id, _ := got.Body["inputs"].(map[string]any)[contract.InputCorrelationID].(string)
		g.add("deployed-verify "+id, "main", "workflow_dispatch")
		w.WriteHeader(http.StatusNoContent)
	case strings.HasSuffix(r.URL.Path, "/runs"):
		reply(w, http.StatusOK, map[string]any{"total_count": len(runs), "workflow_runs": page(r, runs)})
	default:
		for _, run := range runs {
			if strings.HasSuffix(r.URL.Path, fmt.Sprintf("/actions/runs/%d", run.ID)) {
				reply(w, http.StatusOK, run)
				return
			}
		}
		reply(w, http.StatusNotFound, map[string]string{"message": "Not Found"})
	}
}

func page(r *http.Request, runs []*Run) []*Run {
	var size, number int
	_, _ = fmt.Sscan(r.URL.Query().Get("per_page"), &size)
	_, _ = fmt.Sscan(r.URL.Query().Get("page"), &number)
	from := min((number-1)*size, len(runs))
	return runs[from:min(from+size, len(runs))]
}

func reply(w http.ResponseWriter, code int, body any) {
	w.Header().Set("Content-Type", "application/json")
	w.WriteHeader(code)
	_ = json.NewEncoder(w).Encode(body)
}

// Credentials writes the files of the App with a key made for this test. It returns
// their directory and the text of the key.
func Credentials(t testing.TB) (dir, key string) {
	t.Helper()
	private, err := rsa.GenerateKey(rand.Reader, 2048)
	if err != nil {
		t.Fatal(err)
	}
	dir = t.TempDir()
	key = string(pem.EncodeToMemory(&pem.Block{Type: "RSA PRIVATE KEY", Bytes: x509.MarshalPKCS1PrivateKey(private)}))
	Write(t, dir, contract.FileAppID, "12345\n")
	Write(t, dir, contract.FileInstallationID, "67890")
	Write(t, dir, contract.FilePrivateKey, key)
	return dir, key
}

// Write puts one file in dir.
func Write(t testing.TB, dir, name, text string) {
	t.Helper()
	if err := os.WriteFile(filepath.Join(dir, name), []byte(text), 0o600); err != nil {
		t.Fatal(err)
	}
}
