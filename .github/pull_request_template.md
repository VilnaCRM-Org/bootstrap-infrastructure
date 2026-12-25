# Pull Request

<!--- Provide a general summary of your changes in the Title above -->

## Description

<!--- Describe your changes in detail -->

## Related Issue

<!--- This project only accepts pull requests related to open issues -->
<!--- If suggesting a new feature or change, please discuss it in an issue first -->
<!--- If fixing a bug, there should be an issue describing it with steps to reproduce -->
<!--- Please link to the issue here: -->

## Motivation and Context

<!--- Why is this change required? What problem does it solve? -->

## How Has This Been Tested?

<!--- Please describe in detail how you tested your changes. -->
<!--- Include details of your testing environment, and the tests you ran to -->
<!--- see how your change affects other areas of the code, etc. -->

## Screenshots (if appropriate)

## Types of changes

<!--- What types of changes does your code introduce? Put an `x` in all the boxes that apply: -->

- [ ] Bug fix (non-breaking change which fixes an issue)
- [ ] New feature (non-breaking change which adds functionality)
- [ ] Breaking change (fix or feature that would cause existing functionality to change)

## Checklist

<!--- Go over all the following points, and put an `x` in all the boxes that apply. -->
<!--- If you're unsure about any of these, don't hesitate to ask. We're here to help! -->

- [ ] My code follows the code style of this project.
- [ ] I have performed a self-review of my code.
- [ ] I have commented my code, particularly in hard-to-understand areas.
- [ ] My change requires a change to the documentation.
- [ ] I have updated the documentation accordingly.
- [ ] I have read the [**CONTRIBUTING.md**](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/blob/main/CONTRIBUTING.md) document.
- [ ] I have added tests to cover my changes.
- [ ] All new and existing tests passed.
- [ ] You have only one commit (if not, squash them into one commit).

## New add-on or cluster component

<!--- Delete this section if the pull request adds none. docs/platform-security-baseline.md explains each point. -->

- [ ] Its chart and images are pinned by digest in `platform/versions.yaml`.
- [ ] It has an owner in `docs/registers/owners.json`.
- [ ] Its RBAC is minimal, pinned in `platform/rbac/`, and each exception has a reason in `platform/guardrails/reasons.yaml`.
- [ ] Its pods run without root, privileges and host access, and have requests and limits.
- [ ] Network policies allow only the traffic it needs.
- [ ] What holds data has `Prune=false,Delete=false`, a backup and a tested restore.
- [ ] Each new secret has a rotation date in `docs/registers/secret-rotation.json`, never a value.
- [ ] A new control has an entry in `docs/registers/security-controls.json`.
