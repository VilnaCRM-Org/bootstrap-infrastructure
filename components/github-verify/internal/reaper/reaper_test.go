package reaper

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"log/slog"
	"strings"
	"testing"
	"time"

	"github.com/argoproj/argo-rollouts/pkg/apis/rollouts/v1alpha1"
	"github.com/argoproj/argo-rollouts/pkg/client/clientset/versioned/fake"
	kerrors "k8s.io/apimachinery/pkg/api/errors"
	metav1 "k8s.io/apimachinery/pkg/apis/meta/v1"
	"k8s.io/apimachinery/pkg/runtime"
	"k8s.io/apimachinery/pkg/runtime/schema"
	k8stesting "k8s.io/client-go/testing"
)

const inconclusive = v1alpha1.PauseReasonInconclusiveAnalysis

var now = time.Date(2027, 1, 11, 9, 0, 0, 0, time.UTC)

func rollout(name string, reason v1alpha1.PauseReason, age time.Duration) *v1alpha1.Rollout {
	return &v1alpha1.Rollout{
		ObjectMeta: metav1.ObjectMeta{Name: name, Namespace: "website", ResourceVersion: "42", UID: "u1"},
		Status: v1alpha1.RolloutStatus{PauseConditions: []v1alpha1.PauseCondition{
			{Reason: reason, StartTime: metav1.NewTime(now.Add(-age))},
		}},
	}
}

func reap(client *fake.Clientset, at time.Time, namespaces ...string) (string, error) {
	var log bytes.Buffer
	clock := func() time.Time { return at }
	err := Run(context.Background(), client, namespaces, clock, slog.New(slog.NewJSONHandler(&log, nil)))
	return log.String(), err
}

func patches(client *fake.Clientset) []k8stesting.PatchAction {
	var found []k8stesting.PatchAction
	for _, action := range client.Actions() {
		if patch, ok := action.(k8stesting.PatchAction); ok {
			found = append(found, patch)
		} else if !action.Matches("list", "rollouts") && !action.Matches("list", "analysisruns") {
			panic("unexpected call " + action.GetVerb() + " " + action.GetResource().Resource)
		}
	}
	return found
}

func TestOnlyAnOldInconclusivePauseIsAborted(t *testing.T) {
	aborted := rollout("aborted", inconclusive, 2*time.Hour)
	aborted.Status.Abort = true
	noStart := rollout("no-start", inconclusive, 0)
	noStart.Status.PauseConditions[0].StartTime = metav1.Time{}
	running := rollout("running", inconclusive, 0)
	running.Status.PauseConditions = nil
	byUser := rollout("by-user", inconclusive, 0)
	byUser.Status.PauseConditions, byUser.Spec.Paused = nil, true
	client := fake.NewSimpleClientset(
		rollout("old", inconclusive, 61*time.Minute),
		rollout("exact", inconclusive, 60*time.Minute),
		rollout("young", inconclusive, 60*time.Minute-time.Second),
		rollout("step", v1alpha1.PauseReasonCanaryPauseStep, 48*time.Hour),
		rollout("experiment", v1alpha1.PauseReasonInconclusiveExperiment, 48*time.Hour),
		rollout("blue-green", v1alpha1.PauseReasonBlueGreenPause, 48*time.Hour),
		aborted, noStart, running, byUser,
	)
	log, err := reap(client, now, "website")
	if err != nil {
		t.Fatal(err)
	}
	got := map[string]bool{}
	for _, patch := range patches(client) {
		got[patch.GetName()] = true
		if patch.GetSubresource() != "status" || patch.GetNamespace() != "website" {
			t.Errorf("patch of %s/%s", patch.GetNamespace(), patch.GetSubresource())
		}
		if want := `{"metadata":{"resourceVersion":"42"},"status":{"abort":true}}`; string(patch.GetPatch()) != want {
			t.Errorf("patch %s", patch.GetPatch())
		}
	}
	if len(got) != 2 || !got["old"] || !got["exact"] {
		t.Fatalf("aborted %v", got)
	}
	if strings.Count(log, "aborted: ") != 2 {
		t.Fatal(log)
	}
}

func TestAPauseEndsWhenTheClockReachesOneHour(t *testing.T) {
	client := fake.NewSimpleClientset(rollout("site", inconclusive, 0))
	for _, step := range []struct {
		after time.Duration
		want  int
	}{{59 * time.Minute, 0}, {60 * time.Minute, 1}, {65 * time.Minute, 1}} {
		if _, err := reap(client, now.Add(step.after), "website"); err != nil {
			t.Fatal(err)
		}
		if got := len(patches(client)); got != step.want {
			t.Fatalf("%d patches after %s", got, step.after)
		}
	}
}

func TestTheLogNamesTheAnalysis(t *testing.T) {
	ro := rollout("site", inconclusive, time.Hour)
	yes := true
	owner := []metav1.OwnerReference{{UID: ro.UID, Controller: &yes}}
	run := func(name string, phase v1alpha1.AnalysisPhase, owners []metav1.OwnerReference) *v1alpha1.AnalysisRun {
		return &v1alpha1.AnalysisRun{
			ObjectMeta: metav1.ObjectMeta{Name: name, Namespace: "website", OwnerReferences: owners},
			Status:     v1alpha1.AnalysisRunStatus{Phase: phase, Message: "GitHub is unreachable"},
		}
	}
	client := fake.NewSimpleClientset(ro,
		run("mine", v1alpha1.AnalysisPhaseInconclusive, owner),
		run("passed", v1alpha1.AnalysisPhaseSuccessful, owner),
		run("foreign", v1alpha1.AnalysisPhaseInconclusive, nil))
	log, err := reap(client, now, "website")
	if err != nil {
		t.Fatal(err)
	}
	var line struct {
		Analysis []string `json:"analysis"`
	}
	if err := json.Unmarshal([]byte(log), &line); err != nil {
		t.Fatal(err)
	}
	if len(line.Analysis) != 1 || line.Analysis[0] != "mine: GitHub is unreachable" {
		t.Fatal(line.Analysis)
	}
}

func fail(client *fake.Clientset, verb, resource, namespace string, err error) {
	client.PrependReactor(verb, resource, func(a k8stesting.Action) (bool, runtime.Object, error) {
		return a.GetNamespace() == namespace, nil, err
	})
}

func TestARolloutThatChangedIsLeftAlone(t *testing.T) {
	client := fake.NewSimpleClientset(rollout("site", inconclusive, time.Hour))
	conflict := kerrors.NewConflict(schema.GroupResource{Resource: "rollouts"}, "site", errors.New("newer"))
	fail(client, "patch", "rollouts", "website", conflict)
	log, err := reap(client, now, "website")
	if err != nil || strings.Contains(log, "aborted: ") {
		t.Fatal(err, log)
	}
}

func TestAnErrorDoesNotStopTheOtherNamespaces(t *testing.T) {
	client := fake.NewSimpleClientset(rollout("site", inconclusive, time.Hour))
	fail(client, "list", "rollouts", "crm", errors.New("forbidden"))
	fail(client, "list", "analysisruns", "website", errors.New("forbidden"))
	_, err := reap(client, now, "crm", "website")
	if err == nil || !strings.Contains(err.Error(), "list the Rollouts of crm") {
		t.Fatal(err)
	}
	if len(patches(client)) != 1 {
		t.Fatal("website was not looked at")
	}
	client = fake.NewSimpleClientset(rollout("site", inconclusive, time.Hour))
	fail(client, "patch", "rollouts", "website", errors.New("forbidden"))
	if _, err := reap(client, now, "website"); err == nil {
		t.Fatal("a refused patch is no error")
	}
}
