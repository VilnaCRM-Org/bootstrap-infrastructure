// Command edge-waf inspects the requests of the edge with Coraza and the OWASP Core Rule
// Set. Traefik asks it about each request (docs/edge-waf.md).
package main

import (
	"context"
	"errors"
	"flag"
	"fmt"
	"io"
	"net"
	"net/http"
	"os"
	"os/signal"
	"strings"
	"syscall"
	"time"

	"github.com/VilnaCRM-Org/bootstrap-infrastructure/components/edge-waf/internal/server"
	"github.com/VilnaCRM-Org/bootstrap-infrastructure/components/edge-waf/internal/waf"
)

const reportEvery = time.Minute

func main() {
	ctx, stop := signal.NotifyContext(context.Background(), os.Interrupt, syscall.SIGTERM)
	defer stop()
	if err := run(ctx, os.Args[1:], os.Stdout); err != nil {
		fmt.Fprintln(os.Stderr, "edge-waf:", err)
		os.Exit(1)
	}
}

func run(ctx context.Context, args []string, out io.Writer) error {
	flags := flag.NewFlagSet("edge-waf", flag.ContinueOnError)
	flags.SetOutput(io.Discard)
	listen := flags.String("listen", ":8080", "address to listen on")
	mode := flags.String("mode", string(server.Detect), "detect or block")
	maxBody := flags.Int("max-body", 64*1024, "longest body in bytes that is inspected")
	hosts := flags.String("hosts", "", "names with commas between them that the log may show")
	if err := flags.Parse(args); err != nil {
		return err
	}
	if *mode != string(server.Detect) && *mode != string(server.Block) {
		return fmt.Errorf("unknown mode %q", *mode)
	}
	if *maxBody <= 0 || flags.NArg() > 0 {
		return errors.New("usage: edge-waf [--listen address] [--mode detect|block] [--max-body bytes] [--hosts name,name]")
	}
	engine, err := waf.New(*maxBody)
	if err != nil {
		return err
	}
	socket, err := net.Listen("tcp", *listen)
	if err != nil {
		return err
	}
	return serve(ctx, socket, server.New(server.Mode(*mode), int64(*maxBody), strings.Split(*hosts, ","), engine, out))
}

func serve(ctx context.Context, socket net.Listener, handler *server.Server) error {
	mux := http.NewServeMux()
	mux.Handle("/inspect", handler)
	mux.HandleFunc("/healthz", func(http.ResponseWriter, *http.Request) {})
	web := &http.Server{
		Handler: mux, ReadHeaderTimeout: 5 * time.Second, ReadTimeout: 10 * time.Second,
		WriteTimeout: 30 * time.Second, IdleTimeout: 2 * time.Minute,
		// As much as Cloudflare passes. Traefik lets a request with more pass uninspected.
		MaxHeaderBytes: 128 * 1024,
	}
	failed := make(chan error, 1)
	go func() { failed <- web.Serve(socket) }()
	ticker := time.NewTicker(reportEvery)
	defer ticker.Stop()
	for {
		select {
		case <-ticker.C:
			handler.Report()
		case err := <-failed:
			return err
		case <-ctx.Done():
			// The numbers of the last interval count too.
			defer handler.Report()
			end, cancel := context.WithTimeout(context.Background(), 5*time.Second)
			defer cancel()
			if err := web.Shutdown(end); !errors.Is(err, context.DeadlineExceeded) {
				return err
			}
			// A connection without a request can stay open that long. It is no failure.
			return web.Close()
		}
	}
}
