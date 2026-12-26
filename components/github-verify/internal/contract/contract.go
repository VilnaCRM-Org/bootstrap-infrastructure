// Package contract is the one place with the names that this component shares with
// the caller workflow of a service repository (S37.3) and with the AnalysisTemplate
// of the library chart. README.md explains them.
package contract

const (
	// PluginName is the name in the Rollouts configuration and in an AnalysisTemplate.
	PluginName = "vilnacrm/github-verify"

	// CallerWorkflow and CallerRef are fixed here, not in the analysis: the token may
	// dispatch every workflow of the repository, so an analysis must not choose one.
	CallerWorkflow = "deployed-verify.yml"
	CallerRef      = "main"
	// CallerFullRef starts the branch: a tag may be called `main` too.
	CallerFullRef = "refs/heads/" + CallerRef

	InputTargetHost        = "target_host"
	InputShadowTokenSecret = "shadow_token_secret"
	InputImageDigest       = "image_digest"
	InputRollout           = "rollout"
	InputProfile           = "profile"
	// InputCorrelationID must be part of `run-name` in the caller workflow.
	InputCorrelationID = "correlation_id"

	ProfileTest = "test"
	ProfileProd = "prod"

	// Keys of the measurement metadata.
	MetaCorrelationID = "correlation-id"
	MetaDeadline      = "deadline"
	MetaDispatchedAt  = "dispatched-at"
	MetaRunID         = "run-id"
	MetaRunURL        = "run-url"

	// Files of the mounted Secret of the App vilna-dispatch.
	FileAppID          = "app-id"
	FileInstallationID = "installation-id"
	FilePrivateKey     = "private-key"
)
