MUT_DESC="meta-agent tool guidance regains the blanket all-tools grant for security agents"
MUT_CLAIM="validate.sh: meta-agent least-privilege guard catches a blanket security all-tools grant"
MUT_BASELINE_PASS="meta-agent: no blanket all-tools grant"
MUT_EXPECT="FAIL.*meta-agent: grants security agents all tools"

mutate() {
    mut_insert_after "$1/.claude/agents/meta-agent.md" '## Instructions' \
        '   - Security: All tools (comprehensive scanning)'
}
