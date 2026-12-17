# Evidence: S26.1 k3d harness run

`report.json` and `report.md` are the artifact of the `Edge Spike (k3d)` GitHub Actions job on PR #780 head
`330f1ebfcc8799a7890d52c9b34b7a36c33a2c80`: https://github.com/VilnaCRM-Org/bootstrap-infrastructure/actions/runs/49956490726

The job installs the pinned k3d, kubectl and helm with sha256 checks and runs in strict tool mode, so the report has no
"client tool version differs from pin" finding (requirement N1). The tree is clean (`dirty: false`) and the edge verdict is `pass`.
The report holds no secret or key: pins, client versions, probe results, certificate fingerprints and image digests only.

An earlier local run on a developer machine at `2524e8ca45e1af3cabebc66e026afd099258cf09` (kubectl v1.37.3, helm v4.3.2, so an H1
finding) gave the same verdict; it is in git history and is superseded by this CI artifact.
