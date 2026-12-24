// Package verify is the Argo Rollouts metric provider plugin. A measurement is Running
// while the workflow run is in progress, Successful, Failed, or Inconclusive when
// GitHub gives no result. It is never Error: Rollouts would then fail the analysis.
package verify

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"log/slog"
	"regexp"
	"slices"
	"strings"
	"sync"
	"time"

	"github.com/argoproj/argo-rollouts/pkg/apis/rollouts/v1alpha1"
	"github.com/argoproj/argo-rollouts/utils/plugin/types"
	"github.com/google/uuid"
	metav1 "k8s.io/apimachinery/pkg/apis/meta/v1"

	"github.com/VilnaCRM-Org/bootstrap-infrastructure/components/github-verify/internal/contract"
	"github.com/VilnaCRM-Org/bootstrap-infrastructure/components/github-verify/internal/github"
)

const (
	defaultDeadline = 45 * time.Minute
	maxDeadline     = 3 * time.Hour
	pollInterval    = 30 * time.Second
	// GitHub shows a new run in the list some seconds after the dispatch.
	visibleAfter = 2 * time.Minute
	claimAge     = 24 * time.Hour
)

var (
	repositoryName = regexp.MustCompile(`^[A-Za-z0-9-]+/[A-Za-z0-9_][A-Za-z0-9._-]*$`)
	hostName       = regexp.MustCompile(`^[a-z0-9]([a-z0-9-]*[a-z0-9])?(\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)+$`)
	secretName     = regexp.MustCompile(`^[A-Z_][A-Z0-9_]*$`)
	imageDigest    = regexp.MustCompile(`^sha256:[0-9a-f]{64}$`)
	objectName     = regexp.MustCompile(`^[a-z0-9]([a-z0-9-]*[a-z0-9])?$`)
)

// GitHub is what the provider needs from the GitHub API.
type GitHub interface {
	Dispatch(ctx context.Context, repository string, inputs map[string]string) error
	FindRun(ctx context.Context, repository, id string, since time.Time) (*github.Run, error)
	GetRun(ctx context.Context, repository, runID, id string) (*github.Run, error)
}

// Config is the part of an AnalysisTemplate under `provider.plugin`.
type Config struct {
	Repository        string `json:"repository"`
	TargetHost        string `json:"targetHost"`
	ShadowTokenSecret string `json:"shadowTokenSecret"`
	ImageDigest       string `json:"imageDigest"`
	Rollout           string `json:"rollout"`
	Profile           string `json:"profile"`
	Deadline          string `json:"deadline,omitempty"`

	deadline time.Duration
}

// claim remembers a correlation id that this process made. The id is in the status of
// the AnalysisRun before the dispatch. So an id without a claim belongs to an earlier
// process, which may have dispatched it already: it is looked up and never sent again.
type claim struct {
	made time.Time
	sent bool
	err  error
}

// Provider implements the RPC metric provider of Argo Rollouts.
type Provider struct {
	github  GitHub
	allowed []string
	now     func() time.Time
	log     *slog.Logger

	mu     sync.Mutex
	claims map[string]*claim
}

// New returns a provider that dispatches only to the allowed repositories.
func New(client GitHub, allowed []string, now func() time.Time, log *slog.Logger) (*Provider, error) {
	if len(allowed) == 0 {
		return nil, errors.New("the platform allows no repository")
	}
	for _, name := range allowed {
		if !repositoryName.MatchString(name) {
			return nil, fmt.Errorf("%q is not an owner/name repository", name)
		}
	}
	return &Provider{github: client, allowed: allowed, now: now, log: log, claims: map[string]*claim{}}, nil
}

// InitPlugin has nothing to prepare.
func (p *Provider) InitPlugin() types.RpcError { return types.RpcError{} }

// Type names the provider.
func (p *Provider) Type() string { return "github-verify" }

// GetMetadata has nothing to add: the metadata is on each measurement.
func (p *Provider) GetMetadata(v1alpha1.Metric) map[string]string { return map[string]string{} }

// GarbageCollect has nothing to delete: GitHub keeps the runs.
func (p *Provider) GarbageCollect(*v1alpha1.AnalysisRun, v1alpha1.Metric, int) types.RpcError {
	return types.RpcError{}
}

// Run makes the correlation id and sends nothing. The controller first saves the id,
// then Resume dispatches.
func (p *Provider) Run(_ *v1alpha1.AnalysisRun, metric v1alpha1.Metric) v1alpha1.Measurement {
	now := p.now()
	started := metav1.NewTime(now)
	m := v1alpha1.Measurement{StartedAt: &started, Metadata: map[string]string{}}
	cfg, err := p.config(metric)
	if err != nil {
		return p.finish(m, v1alpha1.AnalysisPhaseInconclusive, err.Error())
	}
	id := uuid.NewString()
	m.Metadata[contract.MetaCorrelationID] = id
	m.Metadata[contract.MetaDeadline] = now.Add(cfg.deadline).UTC().Format(time.RFC3339)
	p.mu.Lock()
	for old, entry := range p.claims {
		if now.Sub(entry.made) > claimAge {
			delete(p.claims, old)
		}
	}
	p.claims[id] = &claim{made: now}
	p.mu.Unlock()
	return p.wait(m, 0, "waiting for the dispatch")
}

// Resume dispatches once, finds the run and reads its result.
func (p *Provider) Resume(
	_ *v1alpha1.AnalysisRun, metric v1alpha1.Metric, m v1alpha1.Measurement,
) v1alpha1.Measurement {
	phase, message, delay := p.resume(metric, &m)
	if phase == v1alpha1.AnalysisPhaseRunning {
		return p.wait(m, delay, message)
	}
	return p.finish(m, phase, message)
}

// Terminate stops waiting. It does not cancel the run on GitHub, because the dispatch is
// the only write of the plugin, and it does not claim a success.
func (p *Provider) Terminate(
	_ *v1alpha1.AnalysisRun, _ v1alpha1.Metric, m v1alpha1.Measurement,
) v1alpha1.Measurement {
	return p.finish(m, v1alpha1.AnalysisPhaseInconclusive, "terminated")
}

func (p *Provider) resume(
	metric v1alpha1.Metric, m *v1alpha1.Measurement,
) (v1alpha1.AnalysisPhase, string, time.Duration) {
	const inconclusive = v1alpha1.AnalysisPhaseInconclusive
	cfg, err := p.config(metric)
	if err != nil {
		return inconclusive, err.Error(), 0
	}
	id := m.Metadata[contract.MetaCorrelationID]
	deadline, err := time.Parse(time.RFC3339, m.Metadata[contract.MetaDeadline])
	if uuid.Validate(id) != nil || err != nil || m.StartedAt == nil {
		return inconclusive, "the measurement has no valid correlation id, deadline and start", 0
	}
	ctx := context.Background()

	if m.Metadata[contract.MetaRunID] == "" {
		send, known, before := p.take(id)
		if before != nil {
			return inconclusive, before.Error(), 0
		}
		if send {
			if err := p.github.Dispatch(ctx, cfg.Repository, cfg.inputs(id)); err != nil {
				p.refused(id, err)
				return inconclusive, err.Error(), 0
			}
			m.Metadata[contract.MetaDispatchedAt] = p.now().UTC().Format(time.RFC3339)
			return v1alpha1.AnalysisPhaseRunning, "the workflow is dispatched", pollInterval / 3
		}
		// Some minutes early, because the clocks of a node and of GitHub can differ.
		run, err := p.github.FindRun(ctx, cfg.Repository, id, m.StartedAt.Add(-5*time.Minute))
		if err != nil {
			return inconclusive, err.Error(), 0
		}
		if run == nil {
			sent := known || m.Metadata[contract.MetaDispatchedAt] != ""
			if !sent && p.now().Sub(m.StartedAt.Time) > visibleAfter {
				return inconclusive, "the controller restarted around the dispatch and no run has the id", 0
			}
			return p.running(deadline, "the workflow run is not visible yet")
		}
		m.Metadata[contract.MetaRunID] = fmt.Sprint(run.ID)
		m.Metadata[contract.MetaRunURL] = fmt.Sprintf("https://github.com/%s/actions/runs/%d", cfg.Repository, run.ID)
		return p.judge(run, deadline)
	}
	run, err := p.github.GetRun(ctx, cfg.Repository, m.Metadata[contract.MetaRunID], id)
	if err != nil {
		return inconclusive, err.Error(), 0
	}
	return p.judge(run, deadline)
}

func (p *Provider) judge(run *github.Run, deadline time.Time) (v1alpha1.AnalysisPhase, string, time.Duration) {
	switch {
	case !run.Completed():
		return p.running(deadline, "the workflow run is "+run.Status)
	case run.UpdatedAt.After(deadline):
		return v1alpha1.AnalysisPhaseFailed, "the workflow run ended after its deadline", 0
	case run.Conclusion == "success":
		return v1alpha1.AnalysisPhaseSuccessful, "", 0
	}
	return v1alpha1.AnalysisPhaseFailed, fmt.Sprintf("the workflow run ended with %.40q", run.Conclusion), 0
}

func (p *Provider) running(deadline time.Time, message string) (v1alpha1.AnalysisPhase, string, time.Duration) {
	if !p.now().Before(deadline) {
		return v1alpha1.AnalysisPhaseFailed, "deadline missed: " + message, 0
	}
	return v1alpha1.AnalysisPhaseRunning, message, pollInterval
}

// take says whether the caller must send the dispatch of this id. It says so at most
// once per id, and before the request goes out.
func (p *Provider) take(id string) (send, known bool, before error) {
	p.mu.Lock()
	defer p.mu.Unlock()
	entry, known := p.claims[id]
	if !known {
		return false, false, nil
	}
	send = !entry.sent
	entry.sent = true
	return send, true, entry.err
}

func (p *Provider) refused(id string, err error) {
	p.mu.Lock()
	defer p.mu.Unlock()
	if entry := p.claims[id]; entry != nil {
		entry.err = err
	}
}

func (p *Provider) wait(m v1alpha1.Measurement, delay time.Duration, message string) v1alpha1.Measurement {
	resume := metav1.NewTime(p.now().Add(delay))
	m.Phase, m.Message, m.ResumeAt = v1alpha1.AnalysisPhaseRunning, message, &resume
	return m
}

func (p *Provider) finish(m v1alpha1.Measurement, phase v1alpha1.AnalysisPhase, message string) v1alpha1.Measurement {
	finished := metav1.NewTime(p.now())
	m.Phase, m.Message, m.FinishedAt, m.ResumeAt = phase, message, &finished, nil
	if m.Value == "" && phase != v1alpha1.AnalysisPhaseInconclusive {
		m.Value = strings.ToLower(string(phase))
	}
	p.log.Info("measurement ended", "phase", phase, "message", message,
		"correlationId", m.Metadata[contract.MetaCorrelationID], "run", m.Metadata[contract.MetaRunURL])
	return m
}

func (c Config) inputs(id string) map[string]string {
	return map[string]string{
		contract.InputTargetHost:        c.TargetHost,
		contract.InputShadowTokenSecret: c.ShadowTokenSecret,
		contract.InputImageDigest:       c.ImageDigest,
		contract.InputRollout:           c.Rollout,
		contract.InputProfile:           c.Profile,
		contract.InputCorrelationID:     id,
	}
}

// config reads the analysis. A bad one is Inconclusive: a person has to look at it.
func (p *Provider) config(metric v1alpha1.Metric) (Config, error) {
	var c Config
	decoder := json.NewDecoder(bytes.NewReader(metric.Provider.Plugin[contract.PluginName]))
	decoder.DisallowUnknownFields()
	if err := decoder.Decode(&c); err != nil {
		return c, errors.New("the analysis has no valid configuration for " + contract.PluginName)
	}
	if _, err := decoder.Token(); !errors.Is(err, io.EOF) {
		return c, errors.New("the analysis has no valid configuration for " + contract.PluginName)
	}
	if !slices.Contains(p.allowed, c.Repository) {
		return c, fmt.Errorf("the platform does not allow the repository %.100q", c.Repository)
	}
	for _, field := range []struct {
		name, value string
		pattern     *regexp.Regexp
	}{
		{"targetHost", c.TargetHost, hostName},
		{"shadowTokenSecret", c.ShadowTokenSecret, secretName},
		{"imageDigest", c.ImageDigest, imageDigest},
		{"rollout", c.Rollout, objectName},
	} {
		if !field.pattern.MatchString(field.value) {
			return c, fmt.Errorf("the analysis has no valid %s", field.name)
		}
	}
	if c.Profile != contract.ProfileTest && c.Profile != contract.ProfileProd {
		return c, errors.New("the analysis has no valid profile")
	}
	c.deadline = defaultDeadline
	if c.Deadline != "" {
		var err error
		if c.deadline, err = time.ParseDuration(c.Deadline); err != nil || c.deadline < time.Minute || c.deadline > maxDeadline {
			return c, fmt.Errorf("the deadline of the analysis must be between 1m and %s", maxDeadline)
		}
	}
	return c, nil
}
