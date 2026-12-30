// Package waf inspects requests with Coraza and the OWASP Core Rule Set.
package waf

import (
	"embed"
	"errors"
	"fmt"
	"io/fs"
	"net/http"
	"regexp"
	"slices"
	"strconv"
	"strings"

	crs "github.com/corazawaf/coraza-coreruleset/crs/v4"
	"github.com/corazawaf/coraza/v3"
	"github.com/corazawaf/coraza/v3/types"
	"github.com/corazawaf/coraza/v3/types/variables"
)

//go:embed engine.conf exclusions.conf
var own embed.FS

// The answer of the backend never passes here, so the rules for responses stay out.
const requestRules = "@owasp_crs/REQUEST-*.conf"

// Request is what Traefik says about the request of a visitor.
type Request struct {
	Method, URI, Host string
	Header            http.Header
	Body              []byte
}

// Match is one rule that fired. It says where, never what: no value, no name of a parameter
// that a visitor can choose and no text of the rule that could quote one of them.
type Match struct {
	Rule     int      `json:"rule"`
	Severity string   `json:"severity"`
	Attack   string   `json:"attack,omitempty"`
	Parts    []string `json:"parts"`
}

// Engine holds the compiled rules. It is safe for concurrent use.
type Engine struct{ waf coraza.WAF }

// New compiles the rules. A body longer than maxBody cannot be inspected.
func New(maxBody int) (*Engine, error) {
	return build(maxBody, true)
}

func build(maxBody int, exclusions bool) (*Engine, error) {
	directives, err := own.ReadFile("engine.conf")
	if err != nil {
		return nil, err
	}
	config := coraza.NewWAFConfig().
		WithRootFS(crs.FS).
		// Coraza refuses a body that reaches the limit, not only one above it.
		WithRequestBodyLimit(maxBody + 1).
		WithRequestBodyInMemoryLimit(maxBody + 1).
		WithDirectives(string(directives))
	if exclusions {
		text, err := own.ReadFile("exclusions.conf")
		if err != nil {
			return nil, err
		}
		config = config.WithDirectives(string(text))
	}
	files, err := fs.Glob(crs.FS, requestRules)
	if err != nil {
		return nil, err
	}
	if len(files) == 0 {
		return nil, errors.New("the Core Rule Set is missing")
	}
	for _, name := range files {
		config = config.WithDirectives("Include " + name)
	}
	engine, err := coraza.NewWAF(config)
	if err != nil {
		return nil, fmt.Errorf("compile the rules: %w", err)
	}
	return &Engine{waf: engine}, nil
}

// Inspect returns whether the rules refuse the request, and every rule that fired.
func (e *Engine) Inspect(r Request) (bool, []Match, error) {
	tx := e.waf.NewTransaction()
	defer tx.Close()
	refused, err := run(tx, r)
	if err != nil {
		return false, nil, err
	}
	return refused, matches(tx), nil
}

func run(tx types.Transaction, r Request) (bool, error) {
	tx.ProcessURI(r.URI, r.Method, "HTTP/1.1")
	tx.AddRequestHeader("Host", r.Host)
	tx.SetServerName(r.Host)
	if len(r.Body) > 0 || r.Method == http.MethodPost {
		tx.AddRequestHeader("Content-Length", strconv.Itoa(len(r.Body)))
	}
	for name, values := range r.Header {
		if slices.Contains(ourHeaders, name) {
			continue
		}
		for _, value := range values {
			tx.AddRequestHeader(name, value)
		}
	}
	if tx.ProcessRequestHeaders() != nil {
		return true, nil
	}
	if stopped, _, err := tx.WriteRequestBody(r.Body); stopped != nil || err != nil {
		return stopped != nil, err
	}
	stopped, err := tx.ProcessRequestBody()
	return stopped != nil, err
}

// Traefik and Cloudflare write these over whatever a visitor sends. The rules need none of
// them, and the address of the visitor has no business here. Every other name is inspected.
var ourHeaders = []string{
	"Cf-Connecting-Ip", "Cf-Ray", "Content-Length", "Host",
	"X-Forwarded-For", "X-Forwarded-Host", "X-Forwarded-Method", "X-Forwarded-Port", "X-Forwarded-Proto",
	"X-Forwarded-Server", "X-Forwarded-Uri", "X-Real-Ip",
}

func matches(tx types.Transaction) []Match {
	found := []Match{}
	for _, item := range tx.MatchedRules() {
		rule := item.Rule()
		attack := attackOf(rule.Tags())
		// Rules without this tag only count, or start the next group.
		if attack == "" {
			continue
		}
		parts := []string{}
		for _, data := range item.MatchedDatas() {
			if data.Variable() == variables.TX {
				continue
			}
			part := partOf(data.Variable().Name(), data.Key())
			if !slices.Contains(parts, part) {
				parts = append(parts, part)
			}
		}
		slices.Sort(parts)
		found = append(found, Match{
			Rule: rule.ID(), Severity: rule.Severity().String(), Attack: attack, Parts: parts,
		})
	}
	return found
}

func attackOf(tags []string) string {
	for _, tag := range tags {
		if name, ok := strings.CutPrefix(tag, "attack-"); ok {
			return name
		}
	}
	return ""
}

// Names that say where a false alarm comes from. Every other one could hold data: a body
// that is read as a form becomes the name of a parameter as a whole.
var (
	knownHeaders = []string{
		"accept", "accept-language", "authorization", "content-type", "origin", "referer", "user-agent",
	}
	graphqlPart = regexp.MustCompile(`^json(?:\.\d{1,3})?\.(query|variables|operationName|extensions)(?:\.|$)`)
)

func partOf(collection, key string) string {
	if collection == "REQUEST_HEADERS" && slices.Contains(knownHeaders, strings.ToLower(key)) {
		return collection + ":" + strings.ToLower(key)
	}
	if found := graphqlPart.FindStringSubmatch(key); found != nil && strings.HasPrefix(collection, "ARGS") {
		return collection + ":" + found[1]
	}
	return collection
}
