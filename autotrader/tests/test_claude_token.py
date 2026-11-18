from autotrader.bot import pro


def test_token_read_from_env_file_and_passed_only_when_missing(tmp_path):
    env_file = tmp_path / ".env"
    env_file.write_text('BINANCE_API_KEY=x\nexport CLAUDE_CODE_OAUTH_TOKEN="tok-123"\n')
    assert pro.claude_token(str(env_file)) == "tok-123"
    assert pro.with_claude_token({"A": "1"}, str(env_file))["CLAUDE_CODE_OAUTH_TOKEN"] == "tok-123"
    assert pro.with_claude_token({"CLAUDE_CODE_OAUTH_TOKEN": "own"}, str(env_file))["CLAUDE_CODE_OAUTH_TOKEN"] == "own"


def test_no_token_leaves_env_unchanged(tmp_path):
    env_file = tmp_path / ".env"
    env_file.write_text("BINANCE_API_KEY=x\n")
    assert pro.with_claude_token({"A": "1"}, str(env_file)) == {"A": "1"}
    assert pro.claude_token(str(tmp_path / "missing")) is None
