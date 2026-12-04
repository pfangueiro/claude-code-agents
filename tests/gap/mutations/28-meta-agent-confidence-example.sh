MUT_DESC="meta-agent example usage regains the fabricated numeric activation confidence line"
MUT_CLAIM="validate.sh: meta-agent inert-scaffolding guard catches the obsolete confidence example"
MUT_BASELINE_PASS="meta-agent: no inert confidence/keyword scaffolding"
MUT_EXPECT="FAIL.*meta-agent: contains inert confidence/keyword-weight scaffolding"

mutate() {
    # The exact line the factory used to emit before the repair.
    mut_insert_after "$1/.claude/agents/meta-agent.md" '## Example Usage' \
        'Agent Activation: Confidence 0.85 (Primary: 2, Secondary: 1, Context: 1)'
}
