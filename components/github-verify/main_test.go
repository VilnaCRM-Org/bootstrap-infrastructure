package main

import (
	"bytes"
	"encoding/json"
	"io"
	"log/slog"
	"os"
	"os/exec"
	"path/filepath"
	"strings"
	"testing"
	"time"

	"github.com/argoproj/argo-rollouts/metricproviders/plugin/rpc"
	"github.com/argoproj/argo-rollouts/pkg/apis/rollouts/v1alpha1"
	"github.com/hashicorp/go-hclog"
	goplugin "github.com/hashicorp/go-plugin"

	"github.com/VilnaCRM-Org/bootstrap-infrastructure/components/github-verify/internal/contract"
	"github.com/VilnaCRM-Org/bootstrap-infrastructure/components/github-verify/internal/stub"
)

const runMain = "GITHUB_VERIFY_TEST_RUN_MAIN"

// TestMain lets a test start this binary as the plugin process.
func TestMain(m *testing.M) {
	if os.Getenv(runMain) == "1" {
		main()
		return
	}
	os.Exit(m.Run())
}

// The controller talks to the plugin like this: a child process, a handshake and RPC.
func TestThePluginProcess(t *testing.T) {
	hub := stub.New(t, time.Now)
	credentials, key := stub.Credentials(t)
	command := exec.Command(os.Args[0], "plugin", "--allow-repository=VilnaCRM-Org/website",
		"--credentials="+credentials, "--api-url="+hub.URL)
	command.Env = append(os.Environ(), runMain+"=1")
	var output bytes.Buffer
	client := goplugin.NewClient(&goplugin.ClientConfig{
		HandshakeConfig: handshake,
		Plugins:         map[string]goplugin.Plugin{pluginKey: &rpc.RpcMetricProviderPlugin{}},
		Cmd:             command,
		Stderr:          &output,
		Logger:          hclog.New(&hclog.LoggerOptions{Output: io.Discard}),
	})
	defer client.Kill()
	connection, err := client.Client()
	if err != nil {
		t.Fatal(err)
	}
	raw, err := connection.Dispense(pluginKey)
	if err != nil {
		t.Fatal(err)
	}
	provider := raw.(rpc.MetricProviderPlugin)
	if failure := provider.InitPlugin(); failure.HasError() {
		t.Fatal(failure)
	}
	metric := v1alpha1.Metric{Provider: v1alpha1.MetricProvider{Plugin: map[string]json.RawMessage{
		contract.PluginName: json.RawMessage(`{"repository":"VilnaCRM-Org/website","targetHost":"vilnacrmtest.com",
			"shadowTokenSecret":"SHADOW_TOKEN","imageDigest":"sha256:` + strings.Repeat("a", 64) + `",
			"rollout":"website","profile":"test"}`),
	}}}
	run := &v1alpha1.AnalysisRun{}
	m := provider.Run(run, metric)
	m = provider.Resume(run, metric, m)
	m = provider.Resume(run, metric, m)
	if m.Phase != v1alpha1.AnalysisPhaseRunning || m.Metadata[contract.MetaRunURL] == "" {
		t.Fatalf("%s %s", m.Phase, m.Message)
	}
	hub.Set(m.Metadata[contract.MetaCorrelationID], "completed", "success")
	if m = provider.Resume(run, metric, m); m.Phase != v1alpha1.AnalysisPhaseSuccessful {
		t.Fatalf("%s %s", m.Phase, m.Message)
	}
	client.Kill()
	text := output.String()
	if !strings.Contains(text, "measurement ended") {
		t.Fatalf("the log of the plugin is missing: %s", text)
	}
	for _, secret := range []string{stub.Token, "Bearer", strings.Split(key, "\n")[1]} {
		if strings.Contains(text, secret) {
			t.Fatal("a secret is in the log of the plugin")
		}
	}
}

func TestInstall(t *testing.T) {
	target := filepath.Join(t.TempDir(), "github-verify")
	for range 2 {
		if err := run([]string{"install", target}, slog.Default()); err != nil {
			t.Fatal(err)
		}
	}
	info, err := os.Stat(target)
	if err != nil {
		t.Fatal(err)
	}
	self, err := os.Stat(os.Args[0])
	if err != nil {
		t.Fatal(err)
	}
	if info.Mode().Perm() != 0o555 || info.Size() != self.Size() {
		t.Fatalf("mode %v, size %d", info.Mode(), info.Size())
	}
}

func TestBadArguments(t *testing.T) {
	t.Setenv("KUBERNETES_SERVICE_HOST", "")
	for _, args := range [][]string{
		nil, {"promote"}, {"install"}, {"install", "/does/not/exist/x"}, {"plugin"}, {"plugin", "--odd"},
		{"reaper"}, {"reaper", "--odd"}, {"reaper", "--namespace=website"},
	} {
		if err := run(args, slog.Default()); err == nil {
			t.Errorf("%v is accepted", args)
		}
	}
}
