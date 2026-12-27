---
name: Close a legacy repository
about: One issue for each of the five legacy repositories (docs/close-out.md)
title: "Close out <repository>"
labels: k8s-migration
assignees: ""
---

Do the steps in this order and tick one only when its record is filled in. The commands are in
[the close-out runbook](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/blob/main/docs/close-out.md). A record
is a date like 2027-01-31 with a link or a result, on the line of `Record:`. **Never write the value of a secret here.**

- Repository:
- Done by:
- Second reviewer:

## Steps

- [ ] **C1** Both sites serve from the clusters (S18.6, S19.6)
  - Record:
- [ ] **C2** Nothing live uses a workflow, a file or an image of this repository
  - Record:
- [ ] **C3** All workflows are disabled
  - Record:
- [ ] **C4** The P4 exit record is signed (S0.12)
  - Record:
- [ ] **C5** Every secret is revoked, changed or has a named live reader; secrets, variables and environments are removed
  - Record:
- [ ] **C6** Apps, deploy keys and webhooks are removed, and shared keys are changed
  - Record:
- [ ] **C7** Every pull request and issue is closed or moved, each with its rule
  - Record:
- [ ] **C8** The second reviewer has read C1 to C7 and agrees to the archive
  - Record:
- [ ] **C9** The repository is archived
  - Record:
