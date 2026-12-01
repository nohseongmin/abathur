"""CLI 동작 및 실패 처리."""

import io
import json
import sys

import pytest
import tiktoken

from abathur import cli
from abathur.tokenizer import AnthropicCounter


def test_bench_json_shape(capsys):
    assert cli.main(["bench", "--format", "json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["tokenizer"] == "o200k_base"
    assert data["rules"] and data["anti_rules"] and data["samples"]
    assert 0 < data["overall_ratio"] < 1
    assert data["korean_token_multiple"] > 1


def test_bench_markdown_has_tables(capsys):
    assert cli.main(["bench", "--format", "markdown"]) == 0
    out = capsys.readouterr().out
    assert out.count("|---") >= 4


def test_count_file(tmp_path, capsys):
    target = tmp_path / "sample.md"
    target.write_text("테스트 42개 전부 통과", encoding="utf-8")
    assert cli.main(["count", str(target)]) == 0
    assert "토큰" in capsys.readouterr().out


@pytest.mark.parametrize("text", ["a\r\nb\r\n", "a\nb\n"])
def test_count_preserves_line_endings_for_file_and_stdin(tmp_path, monkeypatch, capsys, text):
    data = text.encode("utf-8")
    target = tmp_path / "sample.md"
    target.write_bytes(data)
    encoding = cli.DEFAULT_ENCODING
    tokens = len(tiktoken.get_encoding(encoding).encode(text))
    expected = f"{tokens} 토큰 ({encoding}, {len(text)}자)\n"

    assert cli.main(["count", str(target)]) == 0
    captured = capsys.readouterr()
    assert captured.out == expected
    assert captured.err == ""

    with io.TextIOWrapper(io.BytesIO(data), encoding="utf-8") as stdin:
        monkeypatch.setattr(sys, "stdin", stdin)
        assert cli.main(["count", "-"]) == 0
    captured = capsys.readouterr()
    assert captured.out == expected
    assert captured.err == ""


@pytest.mark.parametrize("encoding", ["o200k_base", "cl100k_base"])
def test_count_special_token_text_as_ordinary_text(tmp_path, capsys, encoding):
    text = "예시: <|endoftext|> 뒤에도 일반 텍스트가 있습니다."
    target = tmp_path / "sample.md"
    target.write_text(text, encoding="utf-8")
    expected = len(tiktoken.get_encoding(encoding).encode(text, disallowed_special=()))

    assert cli.main(["count", str(target), "--encoding", encoding]) == 0
    captured = capsys.readouterr()
    assert captured.out == f"{expected} 토큰 ({encoding}, {len(text)}자)\n"
    assert captured.err == ""


@pytest.mark.parametrize("price", ["0", "15"])
def test_count_with_price(tmp_path, capsys, price):
    target = tmp_path / "sample.md"
    target.write_text("테스트 42개 전부 통과", encoding="utf-8")
    assert cli.main(["count", str(target), "--price-per-mtok", price]) == 0
    captured = capsys.readouterr()
    assert "비용 환산: $" in captured.out
    assert captured.err == ""


@pytest.mark.parametrize("text, price, expected_cost", [
    ("a", "0.01", "<$0.0001"),
    ("a", "0", "$0.0000"),
    ("", "0.01", "$0.0000"),
    ("a", "100", "$0.0001"),
    ("a", "1000", "$0.0010"),
])
def test_count_distinguishes_small_cost_from_zero(tmp_path, capsys, text, price, expected_cost):
    target = tmp_path / "sample.md"
    target.write_text(text, encoding="utf-8")

    assert cli.main(["count", str(target), "--price-per-mtok", price]) == 0
    captured = capsys.readouterr()
    tokens = 1 if text else 0
    assert captured.out == (
        f"{tokens} 토큰 ({cli.DEFAULT_ENCODING}, {len(text)}자)\n"
        f"비용 환산: {expected_cost}\n"
    )
    assert captured.err == ""


@pytest.mark.parametrize("price", ["-1", "nan", "inf"])
def test_count_rejects_invalid_price(tmp_path, capsys, price):
    target = tmp_path / "sample.md"
    target.write_text("테스트 42개 전부 통과", encoding="utf-8")
    assert cli.main(["count", str(target), "--price-per-mtok", price]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == "오류: 단가는 유한한 0 이상의 숫자여야 합니다.\n"


def test_count_missing_file_fails_cleanly(capsys):
    assert cli.main(["count", "존재하지_않는_파일.md"]) == 1
    err = capsys.readouterr().err
    assert "파일이 없습니다" in err
    assert "Traceback" not in err


def test_count_rejects_oversized_file(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(cli, "MAX_FILE_BYTES", 10)
    target = tmp_path / "big.md"
    target.write_text("가" * 100, encoding="utf-8")
    assert cli.main(["count", str(target)]) == 1
    assert "너무 큽니다" in capsys.readouterr().err


@pytest.mark.skipif(sys.platform == "win32", reason="chmod으로 읽기 권한을 막을 수 없다")
def test_count_unreadable_file_fails_cleanly(tmp_path, capsys):
    target = tmp_path / "secret.md"
    target.write_text("읽을 수 없어야 한다", encoding="utf-8")
    target.chmod(0o000)
    try:
        assert cli.main(["count", str(target)]) == 1
    finally:
        target.chmod(0o644)
    err = capsys.readouterr().err
    assert "파일을 읽을 수 없습니다" in err
    assert "Traceback" not in err


def test_unknown_encoding_fails_cleanly(capsys):
    assert cli.main(["bench", "--encoding", "존재하지않는인코딩"]) == 1
    assert "알 수 없는 tiktoken 인코딩" in capsys.readouterr().err


class _FakeCount:
    input_tokens = 7


class _FakeMessages:
    def __init__(self):
        self.calls = []

    def count_tokens(self, **kwargs):
        self.calls.append(kwargs)
        return _FakeCount()


class _FakeClient:
    def __init__(self):
        self.messages = _FakeMessages()


def test_anthropic_counter_uses_injected_client():
    """네트워크 없이 Anthropic 경로의 계약을 검증한다."""
    fake = _FakeClient()
    counter = AnthropicCounter(model="claude-sonnet-4-5", client=fake)
    assert counter.count("테스트") == 7
    assert counter.count("") == 0, "빈 문자열은 API를 부르지 않아야 한다"
    assert len(fake.messages.calls) == 1
    assert fake.messages.calls[0]["model"] == "claude-sonnet-4-5"


def test_anthropic_counter_requires_key(monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    with pytest.raises(RuntimeError, match="ANTHROPIC_API_KEY"):
        AnthropicCounter()
