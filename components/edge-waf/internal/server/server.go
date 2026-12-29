// Package server answers the ForwardAuth middleware of Traefik: 200 lets a request pass,
// 403 refuses it. Whatever cannot be inspected passes.
package server

import (
	"encoding/json"
	"io"
	"net/http"
	"regexp"
	"slices"
	"strings"
	"sync"
	"time"

	"github.com/VilnaCRM-Org/bootstrap-infrastructure/components/edge-waf/internal/waf"
)

// Mode says what happens with a request that the rules refuse.
type Mode string

// Detect only writes a line. Block also refuses the request.
const (
	Detect Mode = "detect"
	Block  Mode = "block"
)

const (
	// Requests inspected at the same time. The rules can take more than 10 MiB for one with a
	// long cookie, and there is one CPU, so more places would only cost memory.
	atOnce = 2
	// Requests that wait for a place, with their headers but not yet their body.
	inQueue = 64
	// The longest wait. Traefik gives up after a second.
	longestWait = 300 * time.Millisecond
	// Lines about single requests in one interval, so that nobody can fill the log.
	linesPerInterval = 120
)

// Inspector is the part of waf.Engine that the server needs.
type Inspector interface {
	Inspect(waf.Request) (bool, []waf.Match, error)
}

// Server is the handler for Traefik. Report writes and resets its numbers.
type Server struct {
	mode    Mode
	maxBody int64
	engine  Inspector
	hosts   []string
	queue   chan struct{}
	free    chan struct{}

	mu    sync.Mutex
	out   *json.Encoder
	count summary
	spent time.Duration
	lines int
}

// finding is the line about one request. It has no path, no query string, no address, no
// body and no value or name that a visitor chose. host is one of a fixed list.
type finding struct {
	Time       string      `json:"time"`
	Event      string      `json:"event"`
	Mode       Mode        `json:"mode"`
	Host       string      `json:"host"`
	Method     string      `json:"method"`
	TraceID    string      `json:"trace_id,omitempty"`
	WouldBlock bool        `json:"would_block"`
	Blocked    bool        `json:"blocked"`
	Matches    []waf.Match `json:"matches"`
}

type summary struct {
	Time       string `json:"time"`
	Event      string `json:"event"`
	Mode       Mode   `json:"mode"`
	Inspected  int    `json:"inspected"`
	Findings   int    `json:"findings"`
	WouldBlock int    `json:"would_block"`
	Blocked    int    `json:"blocked"`
	// Passed without a look: too many at once, a body above the limit, an error.
	Skipped int `json:"skipped"`
	// Inspected, but Traefik had given up and let the request pass.
	Late int `json:"late"`
	// Findings without a line of their own.
	Unlogged  int   `json:"unlogged"`
	MeanMs    int64 `json:"mean_ms"`
	SlowestMs int64 `json:"slowest_ms"`
}

// New returns a server that writes its lines to out. Only a name of hosts gets into a line.
func New(mode Mode, maxBody int64, hosts []string, engine Inspector, out io.Writer) *Server {
	return &Server{
		mode: mode, maxBody: maxBody, hosts: hosts, engine: engine, queue: make(chan struct{}, inQueue),
		free: make(chan struct{}, atOnce), out: json.NewEncoder(out),
	}
}

func (s *Server) ServeHTTP(w http.ResponseWriter, r *http.Request) {
	if s.refuses(r) {
		w.Header().Set("Cache-Control", "no-store")
		http.Error(w, "Forbidden", http.StatusForbidden)
	}
}

// enter waits for a place. The caller gives it back with leave.
func (s *Server) enter(r *http.Request) bool {
	select {
	case s.queue <- struct{}{}:
		defer func() { <-s.queue }()
	default:
		return false
	}
	end := time.NewTimer(longestWait)
	defer end.Stop()
	select {
	case s.free <- struct{}{}:
		return true
	case <-end.C:
	case <-r.Context().Done():
	}
	return false
}

func (s *Server) leave() { <-s.free }

func (s *Server) refuses(r *http.Request) bool {
	if !s.enter(r) {
		s.skip()
		return false
	}
	defer s.leave()
	body, err := io.ReadAll(io.LimitReader(r.Body, s.maxBody+1))
	uri := r.Header.Get("X-Forwarded-Uri")
	if err != nil || int64(len(body)) > s.maxBody || uri == "" {
		s.skip()
		return false
	}
	request := waf.Request{
		Method: r.Header.Get("X-Forwarded-Method"),
		URI:    uri,
		Host:   r.Header.Get("X-Forwarded-Host"),
		Header: r.Header,
		Body:   body,
	}
	start := time.Now()
	refused, found, err := s.engine.Inspect(request)
	if err != nil {
		s.skip()
		return false
	}
	return s.record(request, refused, found, time.Since(start), r.Context().Err() != nil)
}

func (s *Server) skip() {
	s.mu.Lock()
	defer s.mu.Unlock()
	s.count.Skipped++
}

// record counts the request, writes its line, and returns whether it is refused. Nobody
// reads a late answer, so a late request is never blocked.
func (s *Server) record(r waf.Request, refused bool, found []waf.Match, took time.Duration, late bool) bool {
	s.mu.Lock()
	defer s.mu.Unlock()
	blocked := refused && s.mode == Block && !late
	s.count.Inspected++
	if late {
		s.count.Late++
	}
	s.spent += took
	s.count.SlowestMs = max(s.count.SlowestMs, took.Milliseconds())
	if !refused && len(found) == 0 {
		return false
	}
	s.count.Findings++
	if refused {
		s.count.WouldBlock++
	}
	if blocked {
		s.count.Blocked++
	}
	if s.lines >= linesPerInterval {
		s.count.Unlogged++
		return blocked
	}
	s.lines++
	_ = s.out.Encode(finding{
		Time: now(), Event: "waf_finding", Mode: s.mode,
		Host: s.hostOf(r.Host), Method: methodOf(r.Method), TraceID: rayOf(r.Header.Get("Cf-Ray")),
		WouldBlock: refused, Blocked: blocked, Matches: found,
	})
	return blocked
}

// Report writes one line with the numbers since the last one, also when all are 0: a
// missing line means that nothing is inspected.
func (s *Server) Report() {
	s.mu.Lock()
	defer s.mu.Unlock()
	line := s.count
	line.Time, line.Event, line.Mode = now(), "waf_summary", s.mode
	if line.Inspected > 0 {
		line.MeanMs = s.spent.Milliseconds() / int64(line.Inspected)
	}
	_ = s.out.Encode(line)
	s.count, s.spent, s.lines = summary{}, 0, 0
}

func now() string { return time.Now().UTC().Format(time.RFC3339) }

// A program in the cluster can send any text in these, so only known ones get into a line.
var (
	rayForm = regexp.MustCompile(`^[0-9a-f]{16}(?:-[A-Z]{3})?$`)
	methods = []string{"GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"}
)

func (s *Server) hostOf(text string) string {
	name, _, _ := strings.Cut(strings.ToLower(text), ":")
	if slices.Contains(s.hosts, name) {
		return name
	}
	return "other"
}

func methodOf(text string) string {
	if slices.Contains(methods, text) {
		return text
	}
	return "other"
}

func rayOf(text string) string {
	if rayForm.MatchString(text) {
		return text
	}
	return ""
}
