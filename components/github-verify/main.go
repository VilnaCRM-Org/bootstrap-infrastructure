// Command github-verify is one binary with three parts: the metric provider plugin of
// Argo Rollouts, the reaper of inconclusive pauses and the installer of the plugin.
package main

import (
	"context"
	"errors"
	"flag"
	"fmt"
	"io"
	"log/slog"
	"os"
	"path/filepath"
	"time"

	"github.com/argoproj/argo-rollouts/metricproviders/plugin/rpc"
	rollouts "github.com/argoproj/argo-rollouts/pkg/client/clientset/versioned"
	goplugin "github.com/hashicorp/go-plugin"
	"k8s.io/client-go/rest"

	"github.com/VilnaCRM-Org/bootstrap-infrastructure/components/github-verify/internal/github"
	"github.com/VilnaCRM-Org/bootstrap-infrastructure/components/github-verify/internal/reaper"
	"github.com/VilnaCRM-Org/bootstrap-infrastructure/components/github-verify/internal/verify"
)

type list []string

func (l *list) String() string         { return fmt.Sprint(*l) }
func (l *list) Set(value string) error { *l = append(*l, value); return nil }

func main() {
	log := slog.New(slog.NewJSONHandler(os.Stderr, nil))
	if err := run(os.Args[1:], log); err != nil {
		log.Error("github-verify failed", "error", err.Error())
		os.Exit(1)
	}
}

func run(args []string, log *slog.Logger) error {
	if len(args) == 0 {
		return errors.New("usage: github-verify plugin|reaper|install")
	}
	flags := flag.NewFlagSet(args[0], flag.ContinueOnError)
	flags.SetOutput(io.Discard)
	switch args[0] {
	case "plugin":
		var allowed list
		flags.Var(&allowed, "allow-repository", "owner/name that an analysis may name; repeat it")
		credentials := flags.String("credentials", "", "directory with the files of the App")
		api := flags.String("api-url", github.DefaultAPI, "GitHub API; another one is for tests only")
		if err := flags.Parse(args[1:]); err != nil {
			return err
		}
		client := github.New(*api, *credentials, time.Now, time.Sleep)
		provider, err := verify.New(client, allowed, time.Now, log)
		if err != nil {
			return err
		}
		goplugin.Serve(&goplugin.ServeConfig{
			HandshakeConfig: handshake,
			Plugins:         map[string]goplugin.Plugin{pluginKey: &rpc.RpcMetricProviderPlugin{Impl: provider}},
		})
		return nil
	case "reaper":
		var namespaces list
		flags.Var(&namespaces, "namespace", "namespace with Rollouts; repeat it")
		if err := flags.Parse(args[1:]); err != nil {
			return err
		}
		if len(namespaces) == 0 {
			return errors.New("the reaper needs a --namespace")
		}
		config, err := rest.InClusterConfig()
		if err != nil {
			return err
		}
		config.Timeout = 30 * time.Second
		client, err := rollouts.NewForConfig(config)
		if err != nil {
			return err
		}
		return reaper.Run(context.Background(), client, namespaces, time.Now, log)
	case "install":
		if len(args) != 2 {
			return errors.New("usage: github-verify install <file>")
		}
		return install(args[1])
	}
	return fmt.Errorf("unknown command %q", args[0])
}

// The values that Argo Rollouts expects of a metric provider plugin.
var handshake = goplugin.HandshakeConfig{
	ProtocolVersion:  1,
	MagicCookieKey:   "ARGO_ROLLOUTS_RPC_PLUGIN",
	MagicCookieValue: "metricprovider",
}

const pluginKey = "RpcMetricProviderPlugin"

// install copies this binary to target. The image has no shell and no cp.
func install(target string) error {
	self, err := os.Executable()
	if err != nil {
		return err
	}
	from, err := os.Open(self)
	if err != nil {
		return err
	}
	defer func() { _ = from.Close() }()
	part, err := os.CreateTemp(filepath.Dir(target), ".part-*")
	if err != nil {
		return err
	}
	defer func() { _ = os.Remove(part.Name()) }()
	_, err = io.Copy(part, from)
	if err = errors.Join(err, part.Chmod(0o555), part.Close()); err != nil {
		return err
	}
	return os.Rename(part.Name(), target)
}
