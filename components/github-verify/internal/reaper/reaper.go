// Package reaper aborts a Rollout that an inconclusive analysis has paused for too
// long. The stable revision keeps serving. It never promotes.
package reaper

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"log/slog"
	"time"

	"github.com/argoproj/argo-rollouts/pkg/apis/rollouts/v1alpha1"
	rollouts "github.com/argoproj/argo-rollouts/pkg/client/clientset/versioned"
	kerrors "k8s.io/apimachinery/pkg/api/errors"
	metav1 "k8s.io/apimachinery/pkg/apis/meta/v1"
	"k8s.io/apimachinery/pkg/types"
)

// MaxPause is the age at which a pause ends (S37.4).
const MaxPause = 60 * time.Minute

// Run looks once at every Rollout of the namespaces.
func Run(
	ctx context.Context, client rollouts.Interface, namespaces []string, now func() time.Time, log *slog.Logger,
) error {
	var failed error
	for _, namespace := range namespaces {
		list, err := client.ArgoprojV1alpha1().Rollouts(namespace).List(ctx, metav1.ListOptions{})
		if err != nil {
			failed = errors.Join(failed, fmt.Errorf("list the Rollouts of %s: %w", namespace, err))
			continue
		}
		for i := range list.Items {
			ro := &list.Items[i]
			if !Expired(ro, now()) {
				continue
			}
			if err := abort(ctx, client, ro, log); err != nil {
				failed = errors.Join(failed, fmt.Errorf("abort %s/%s: %w", namespace, ro.Name, err))
			}
		}
	}
	return failed
}

// Expired says whether an inconclusive analysis has paused the Rollout for MaxPause.
func Expired(ro *v1alpha1.Rollout, now time.Time) bool {
	if ro.Status.Abort {
		return false
	}
	for _, pause := range ro.Status.PauseConditions {
		if pause.Reason == v1alpha1.PauseReasonInconclusiveAnalysis &&
			!pause.StartTime.IsZero() && now.Sub(pause.StartTime.Time) >= MaxPause {
			return true
		}
	}
	return false
}

func abort(ctx context.Context, client rollouts.Interface, ro *v1alpha1.Rollout, log *slog.Logger) error {
	// With the version, the server refuses the patch when somebody has resumed or
	// changed the Rollout since the list.
	patch, err := json.Marshal(map[string]any{
		"metadata": map[string]string{"resourceVersion": ro.ResourceVersion},
		"status":   map[string]bool{"abort": true},
	})
	if err != nil {
		return err
	}
	log = log.With("namespace", ro.Namespace, "rollout", ro.Name)
	_, err = client.ArgoprojV1alpha1().Rollouts(ro.Namespace).Patch(
		ctx, ro.Name, types.MergePatchType, patch, metav1.PatchOptions{}, "status")
	if kerrors.IsConflict(err) || kerrors.IsNotFound(err) {
		log.Info("the Rollout has changed, the next run looks again")
		return nil
	}
	if err != nil {
		return err
	}
	log.Warn("aborted: an inconclusive analysis has paused the Rollout for 60 minutes",
		"analysis", inconclusiveRuns(ctx, client, ro))
	return nil
}

// inconclusiveRuns names the analyses behind the pause, for the log only.
func inconclusiveRuns(ctx context.Context, client rollouts.Interface, ro *v1alpha1.Rollout) []string {
	names := []string{}
	list, err := client.ArgoprojV1alpha1().AnalysisRuns(ro.Namespace).List(ctx, metav1.ListOptions{})
	if err != nil {
		return names
	}
	for i := range list.Items {
		run := &list.Items[i]
		if metav1.IsControlledBy(run, ro) && run.Status.Phase == v1alpha1.AnalysisPhaseInconclusive {
			names = append(names, run.Name+": "+run.Status.Message)
		}
	}
	return names
}
