# Live development on the local cluster (S10.3, docs/local-cluster.md): `make stack-tilt`.
#
# Every enabled service of local/services.yaml is one resource. A change in its checkout
# builds the image, pushes it to the local registry and lets Argo CD install the chart,
# with the same script as `make stack-up`. Tilt cannot put the image into the manifests
# itself: it would use a tag, and the admission policies accept only a digest.

NAME = os.getenv('VILNA_LOCAL_SERVICES', '')
PYTHON = os.getenv('VILNA_LOCAL_PYTHON', '')
if not NAME or not PYTHON:
    fail('start Tilt with `make stack-tilt`, which prepares the cluster first')

arguments = decode_json(os.getenv('VILNA_LOCAL_ARGS', '[]'))
context = 'k3d-' + arguments[arguments.index('--name') + 1]
allow_k8s_contexts(context)
if k8s_context() != context:
    fail('this Tiltfile works on the local cluster only, not on ' + k8s_context())

services_file = arguments[arguments.index('--services-file') + 1]
services = read_yaml(services_file)['services']
checkouts = {}
for index, item in enumerate(arguments):
    if item == '--checkout':
        name, _, path = arguments[index + 1].partition('=')
        checkouts[name] = path

# Nothing about this computer goes to the maker of Tilt.
analytics_settings(enable=False)
disable_snapshots()


def watched(checkout):
    """The top level of a checkout without what its .gitignore names (node_modules, dist)."""
    argv = ['git', '-C', checkout, 'ls-files', '--cached', '--others', '--exclude-standard']
    names = {}
    for line in str(local(argv, quiet=True, echo_off=True)).splitlines():
        names[os.path.join(checkout, line.split('/')[0])] = True
    return names.keys()


# Tilt stops a deployment after 30 seconds by default. The script builds the image and
# waits for Argo CD in it, and has its own limits for both. One service at a time: two
# builds together need more memory than the smallest computer of the guide has.
update_settings(k8s_upsert_timeout_secs=3600, max_parallel_updates=1)

script = [PYTHON, os.path.join(config.main_dir, 'scripts/platform_local.py')]
k8s_kind('Rollout', api_version='argoproj.io/v1alpha1', pod_readiness='wait')

for name in NAME.split(','):
    service = services[name]
    checkout = checkouts.get(name, os.path.join(config.main_dir, service['path']))
    dockerfile = service.get('build', {}).get('dockerfile', 'Dockerfile')
    deps = [services_file]
    if os.path.exists(os.path.join(checkout, dockerfile)):
        deps += watched(checkout)
        # What a service adds for itself, for example a button that runs its tests. The
        # service itself is already a resource here.
        fragment = os.path.join(checkout, 'deploy/Tiltfile')
        if os.path.exists(fragment):
            include(fragment)
    else:
        # The resource itself fails, or runs the release; the script names both cases.
        warn('%s: no checkout of %s at %s; run `git clone https://github.com/%s.git %s`' % (
            name, service['repository'], checkout, service['repository'], service['path']))
    k8s_custom_deploy(
        name,
        apply_cmd=script + ['deploy', name, '--print-object'] + arguments,
        delete_cmd=script + ['remove', name] + arguments,
        deps=deps,
    )
    host = service.get('host', '')
    if host:
        port = arguments[arguments.index('--http-port') + 1]
        suffix = '' if port == '80' else ':' + port
        k8s_resource(name, links=[link('http://' + host + suffix, host)], labels=['services'])
    else:
        k8s_resource(name, labels=['services'])
