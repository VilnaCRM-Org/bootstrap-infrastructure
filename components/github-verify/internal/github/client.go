// Package github holds the few GitHub API calls of the plugin. The only write is the
// dispatch of the caller workflow. No error holds a token, a key or a response body.
package github

import (
	"bytes"
	"context"
	"crypto"
	"crypto/rand"
	"crypto/rsa"
	"crypto/sha256"
	"crypto/x509"
	"encoding/base64"
	"encoding/json"
	"encoding/pem"
	"errors"
	"fmt"
	"io"
	"net/http"
	"net/url"
	"os"
	"path/filepath"
	"regexp"
	"strings"
	"sync"
	"time"

	"github.com/VilnaCRM-Org/bootstrap-infrastructure/components/github-verify/internal/contract"
)

const (
	// DefaultAPI is the address of the GitHub API.
	DefaultAPI = "https://api.github.com"

	apiVersion  = "2022-11-28"
	maxBody     = 8 << 20
	perPage     = 100
	maxPages    = 10
	attempts    = 3
	tokenMargin = 5 * time.Minute
)

var (
	numeric  = regexp.MustCompile(`^[1-9][0-9]*$`)
	statuses = map[string]bool{
		"completed": true, "in_progress": true, "pending": true,
		"queued": true, "requested": true, "waiting": true,
	}
)

// event is what starts the caller workflow.
const event = "workflow_dispatch"

// Run is a workflow run.
type Run struct {
	ID         int64     `json:"id"`
	Title      string    `json:"display_title"`
	Branch     string    `json:"head_branch"`
	Event      string    `json:"event"`
	Status     string    `json:"status"`
	Conclusion string    `json:"conclusion"`
	UpdatedAt  time.Time `json:"updated_at"`
}

// Completed says whether the run has ended.
func (r Run) Completed() bool { return r.Status == "completed" }

// from says whether the run is the one of the dispatch with this id. The id is public in
// the name of the run, so a run of another branch or event may carry it too.
func (r Run) from(id string) bool {
	return strings.Contains(r.Title, id) && r.Branch == contract.CallerRef && r.Event == event
}

func (r Run) check() error {
	if r.ID <= 0 || !statuses[r.Status] || r.Completed() == (r.Conclusion == "") {
		return errors.New("GitHub sent a workflow run that is not understood")
	}
	return nil
}

type token struct {
	value   string
	expires time.Time
}

// Client calls the GitHub API as an installation of the App vilna-dispatch.
type Client struct {
	api         string
	credentials string
	http        *http.Client
	now         func() time.Time
	sleep       func(time.Duration)

	mu     sync.Mutex
	tokens map[string]token
}

// New returns a client that reads the App credentials from the files in credentials.
func New(api, credentials string, now func() time.Time, sleep func(time.Duration)) *Client {
	return &Client{
		api:         strings.TrimRight(api, "/"),
		credentials: credentials,
		now:         now,
		sleep:       sleep,
		tokens:      map[string]token{},
		http: &http.Client{
			Timeout: 15 * time.Second,
			// A redirect means that the repository moved. The token stays here.
			CheckRedirect: func(*http.Request, []*http.Request) error { return http.ErrUseLastResponse },
		},
	}
}

// Dispatch starts the caller workflow. It never repeats the request: after a lost
// answer nobody knows whether the run exists.
func (c *Client) Dispatch(ctx context.Context, repository string, inputs map[string]string) error {
	auth, err := c.installationToken(ctx, repository)
	if err != nil {
		return err
	}
	path := "/repos/" + repository + "/actions/workflows/" + contract.CallerWorkflow + "/dispatches"
	body := map[string]any{"ref": contract.CallerFullRef, "inputs": inputs}
	return c.call(ctx, http.MethodPost, path, auth, "the dispatch", body, nil, 1)
}

// FindRun returns the run whose name holds the correlation id, or nil.
func (c *Client) FindRun(ctx context.Context, repository, id string, since time.Time) (*Run, error) {
	auth, err := c.installationToken(ctx, repository)
	if err != nil {
		return nil, err
	}
	var found *Run
	for page := 1; page <= maxPages; page++ {
		query := url.Values{
			"event":    {event},
			"branch":   {contract.CallerRef},
			"created":  {">=" + since.UTC().Format(time.RFC3339)},
			"per_page": {fmt.Sprint(perPage)},
			"page":     {fmt.Sprint(page)},
		}
		path := "/repos/" + repository + "/actions/workflows/" + contract.CallerWorkflow + "/runs?" + query.Encode()
		var answer struct {
			Runs *[]Run `json:"workflow_runs"`
		}
		if err := c.call(ctx, http.MethodGet, path, auth, "the list of runs", nil, &answer, attempts); err != nil {
			return nil, err
		}
		if answer.Runs == nil {
			return nil, errors.New("GitHub sent a list of runs that is not understood")
		}
		for _, run := range *answer.Runs {
			if !run.from(id) {
				continue
			}
			if err := run.check(); err != nil {
				return nil, err
			}
			// A list can shift between two pages and show a run twice.
			if found != nil && found.ID != run.ID {
				return nil, errors.New("more than one workflow run has the correlation id")
			}
			found = &run
		}
		if len(*answer.Runs) < perPage {
			break
		}
	}
	return found, nil
}

// GetRun returns the run with a known number.
func (c *Client) GetRun(ctx context.Context, repository, runID, id string) (*Run, error) {
	if !numeric.MatchString(runID) {
		return nil, errors.New("the measurement holds no valid run number")
	}
	auth, err := c.installationToken(ctx, repository)
	if err != nil {
		return nil, err
	}
	var run Run
	path := "/repos/" + repository + "/actions/runs/" + runID
	if err := c.call(ctx, http.MethodGet, path, auth, "the workflow run", nil, &run, attempts); err != nil {
		return nil, err
	}
	if err := run.check(); err != nil {
		return nil, err
	}
	if fmt.Sprint(run.ID) != runID || !run.from(id) {
		return nil, errors.New("GitHub sent another workflow run than the one asked for")
	}
	return &run, nil
}

// installationToken returns a token for one repository with the one permission that
// the plugin needs, and keeps it until shortly before it expires.
func (c *Client) installationToken(ctx context.Context, repository string) (string, error) {
	c.mu.Lock()
	defer c.mu.Unlock()
	if kept, ok := c.tokens[repository]; ok && c.now().Before(kept.expires.Add(-tokenMargin)) {
		return kept.value, nil
	}
	jwt, installation, err := c.appJWT()
	if err != nil {
		return "", err
	}
	_, name, _ := strings.Cut(repository, "/")
	body := map[string]any{
		"repositories": []string{name},
		"permissions":  map[string]string{"actions": "write"},
	}
	var answer struct {
		Token     string    `json:"token"`
		ExpiresAt time.Time `json:"expires_at"`
	}
	path := "/app/installations/" + installation + "/access_tokens"
	if err := c.call(ctx, http.MethodPost, path, jwt, "the App token", body, &answer, attempts); err != nil {
		return "", err
	}
	if answer.Token == "" || !answer.ExpiresAt.After(c.now()) {
		return "", errors.New("GitHub sent an App token that is not understood")
	}
	c.tokens[repository] = token{answer.Token, answer.ExpiresAt}
	return answer.Token, nil
}

// appJWT signs the request for a token. It reads the files each time, so a rotated key
// needs no restart.
func (c *Client) appJWT() (jwt, installation string, err error) {
	app, err := c.numberFile(contract.FileAppID)
	if err != nil {
		return "", "", err
	}
	if installation, err = c.numberFile(contract.FileInstallationID); err != nil {
		return "", "", err
	}
	key, err := c.privateKey()
	if err != nil {
		return "", "", err
	}
	now := c.now()
	claims, err := json.Marshal(map[string]any{
		// One minute back, because the clocks of a node and of GitHub can differ.
		"iat": now.Add(-time.Minute).Unix(),
		"exp": now.Add(8 * time.Minute).Unix(),
		"iss": app,
	})
	if err != nil {
		return "", "", errors.New("cannot build the App JWT")
	}
	encode := base64.RawURLEncoding.EncodeToString
	signed := encode([]byte(`{"alg":"RS256","typ":"JWT"}`)) + "." + encode(claims)
	sum := sha256.Sum256([]byte(signed))
	signature, err := rsa.SignPKCS1v15(rand.Reader, key, crypto.SHA256, sum[:])
	if err != nil {
		return "", "", errors.New("cannot sign the App JWT")
	}
	return signed + "." + encode(signature), installation, nil
}

func (c *Client) numberFile(name string) (string, error) {
	data, err := os.ReadFile(filepath.Join(c.credentials, name))
	value := strings.TrimSpace(string(data))
	if err != nil || !numeric.MatchString(value) {
		return "", fmt.Errorf("the credential file %s is missing or is not a number", name)
	}
	return value, nil
}

func (c *Client) privateKey() (*rsa.PrivateKey, error) {
	bad := fmt.Errorf("the credential file %s is missing or is not an RSA key", contract.FilePrivateKey)
	data, err := os.ReadFile(filepath.Join(c.credentials, contract.FilePrivateKey))
	if err != nil {
		return nil, bad
	}
	block, _ := pem.Decode(data)
	if block == nil {
		return nil, bad
	}
	if key, err := x509.ParsePKCS1PrivateKey(block.Bytes); err == nil {
		return key, nil
	}
	parsed, err := x509.ParsePKCS8PrivateKey(block.Bytes)
	key, ok := parsed.(*rsa.PrivateKey)
	if err != nil || !ok {
		return nil, bad
	}
	return key, nil
}

// call sends one request, up to `tries` times when GitHub gives no useful answer.
func (c *Client) call(ctx context.Context, method, path, auth, what string, body, into any, tries int) error {
	var payload []byte
	if body != nil {
		var err error
		if payload, err = json.Marshal(body); err != nil {
			return fmt.Errorf("cannot build the request for %s", what)
		}
	}
	for try := 1; ; try++ {
		again, err := c.once(ctx, method, path, auth, what, payload, into)
		if err == nil || !again || try >= tries {
			return err
		}
		c.sleep(time.Duration(try) * time.Second)
	}
}

func (c *Client) once(
	ctx context.Context, method, path, auth, what string, payload []byte, into any,
) (again bool, err error) {
	request, err := http.NewRequestWithContext(ctx, method, c.api+path, bytes.NewReader(payload))
	if err != nil {
		return false, fmt.Errorf("cannot build the request for %s", what)
	}
	request.Header.Set("Accept", "application/vnd.github+json")
	request.Header.Set("Authorization", "Bearer "+auth)
	request.Header.Set("User-Agent", "github-verify")
	request.Header.Set("X-GitHub-Api-Version", apiVersion)
	response, err := c.http.Do(request)
	if err != nil {
		return true, fmt.Errorf("GitHub is unreachable for %s", what)
	}
	defer func() { _ = response.Body.Close() }()
	switch code := response.StatusCode; {
	case code == http.StatusTooManyRequests, code == http.StatusForbidden && limited(response.Header):
		return false, fmt.Errorf("GitHub refused %s: rate limit (HTTP %d)", what, code)
	case code < 200 || code > 299:
		return code >= 500, fmt.Errorf("GitHub refused %s (HTTP %d)", what, code)
	}
	if into == nil {
		return false, nil
	}
	data, err := io.ReadAll(io.LimitReader(response.Body, maxBody))
	if err != nil {
		return true, fmt.Errorf("GitHub is unreachable for %s", what)
	}
	if json.Unmarshal(data, into) != nil {
		return false, fmt.Errorf("GitHub sent an answer for %s that is not understood", what)
	}
	return false, nil
}

func limited(header http.Header) bool {
	return header.Get("Retry-After") != "" || header.Get("X-RateLimit-Remaining") == "0"
}
