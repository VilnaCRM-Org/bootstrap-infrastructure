# Checking signatures without internet access

For a client that runs our images in a closed network (S6.8 and S23.6, issues 443 and 611).
The key of the owner is the authority. Nothing here contacts Sigstore.

## What you need

- cosign in the version of `tools.cosign` in `platform/versions.yaml`, and Python 3.11.
- From this repository, over a channel that you trust: `scripts/offline_signatures.py`,
  `platform/signing/cosign.pub` (the key of the owner),
  `platform/signing/trusted_root.json` (the public keys of Sigstore's log and certificate
  authority) and `platform/signing/workflow-commits.txt` (the versions of our workflow that may
  sign, for `--keyless`).
- A registry inside your network. Tested with `registry:3.0.0`. With `crane registry serve`, which
  ignores the header `Accept`, `mirror` fails with `fallback tag manifest is not an OCI image index`.
- If the registry needs a login: `cosign login registry.example`. The check finds the login in
  `$DOCKER_CONFIG`, or else in `~/.docker`. Without it a good image is `NOT verified` too, and the
  message of cosign above that line says `UNAUTHORIZED`.

## Mirror an image

On a machine that reaches both `ghcr.io` and your registry:

```bash
python scripts/offline_signatures.py mirror --image ghcr.io/vilnacrm-org/website@sha256:<digest> --to registry.example/vilnacrm/website
```

It prints the new name with the same digest. Do not use a single `cosign copy` instead: v3.1.6
then writes the image under the tag that must hold the list of signatures, and a later check
says `no signatures found`.

## Check it

Inside the closed network:

```bash
python scripts/offline_signatures.py verify --registry registry.example --image registry.example/vilnacrm/website@sha256:<digest>
```

Run the image only when it prints `verified` (exit code 0). The tool gives cosign a proxy that
does not exist, so a check can never depend on the internet. `--registry` is the one host that
it may reach. Always check the digest that you deploy, never a tag.

The same by hand:

```bash
cosign verify --trusted-root platform/signing/trusted_root.json --key platform/signing/cosign.pub registry.example/vilnacrm/website@sha256:<digest>
```

Without `--trusted-root` cosign asks `tuf-repo-cdn.sigstore.dev` and fails. Do not use
`--insecure-ignore-tlog`.

## Expired certificates

The keyless signature has a certificate of Sigstore that is valid for about ten minutes, so it
is always expired when you check it. That is no error: the log entry inside the signature
proves that it was made in time, and the check passes. To try it, add
`--keyless VilnaCRM-Org/website`, the repository that the image was built from. The certificate
must name this repository, its branch `main` and a push, because all services sign with the same
workflow.

It can fail later if Sigstore changes its keys and your `trusted_root.json` is too old or too
new to have the right ones. Then:

1. Check with the key of the owner. This is the default and the fallback.
2. Take the current `trusted_root.json` from `main` of this repository.
3. If the key fails too, do not run the image, and tell the maintainers.

The check with the key also reads the log entry, so it needs a `trusted_root.json` that knows
the key of the log.

## Update of `trusted_root.json`

It is the file `targets/trusted_root.json` of `sigstore/root-signing`, taken on 2026-12-23. Its
sha256 equals the one in the signed `metadata/targets.json` of that repository. Take a new copy
when Sigstore adds a log or an authority, and compare the sha256 in the same way.

## The drill

It mirrors a published image into a registry on this machine and expects the key and the
keyless signature to pass. A foreign key, the repository of another service, a changed image and
a changed image with the signatures of the real one must fail.

```bash
docker run --rm -d --name offline-drill -p 127.0.0.1:5000:5000 registry:3.0.0
```

```bash
cosign generate-key-pair --output-key-prefix foreign
```

```bash
python scripts/offline_signatures.py drill --image ghcr.io/vilnacrm-org/website@sha256:<digest> --foreign-key foreign.pub --repository VilnaCRM-Org/website
```

It passed on 2026-12-23 with the image that `deploy/chart/release.yaml` of the website names
(`sha256:71996128b498…`).
