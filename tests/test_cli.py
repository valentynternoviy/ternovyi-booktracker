from pathlib import Path

import pytest

from booktracker.cli import main


def test_missing_file_exits_with_code_1(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("sys.argv", ["booktracker", str(tmp_path / "no.jsonl")])
    with pytest.raises(SystemExit) as exc:
        main()
    assert exc.value.code == 1


def test_unsupported_file_exits_with_code_1(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("sys.argv", ["booktracker", str(tmp_path / "file.xml")])
    with pytest.raises(SystemExit) as exc:
        main()
    assert exc.value.code == 1


def test_main_prints_summary(
    jsonl_file: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr("sys.argv", ["booktracker", str(jsonl_file)])
    main()
    out = capsys.readouterr().out
    assert "Прочитано записів: 4" in out
    assert "Залишилось: 2" in out


def test_flag_beats_environment(
    jsonl_file: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Пріоритет: аргумент командного рядка > змінна середовища > .env."""
    levels: list[str] = []
    monkeypatch.setattr("booktracker.cli.setup", levels.append)
    monkeypatch.setenv("LOG_LEVEL", "ERROR")
    monkeypatch.setattr(
        "sys.argv",
        ["booktracker", str(jsonl_file), "--log-level", "DEBUG"],
    )
    main()
    assert levels == ["DEBUG"]


def test_environment_beats_default(
    jsonl_file: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    levels: list[str] = []
    monkeypatch.setattr("booktracker.cli.setup", levels.append)
    monkeypatch.setenv("LOG_LEVEL", "WARNING")
    monkeypatch.setattr("sys.argv", ["booktracker", str(jsonl_file)])
    main()
    assert levels == ["WARNING"]


def test_main_with_db(
    jsonl_file: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    db_file = tmp_path / "books.db"
    monkeypatch.setattr(
        "sys.argv",
        ["booktracker", str(jsonl_file), "--db", str(db_file)],
    )
    main()
    out = capsys.readouterr().out
    assert "Записано в базу: 2" in out

    # Повторний запуск
    main()
    out2 = capsys.readouterr().out
    assert "Записано в базу: 0" in out2


def test_no_sources_exits_with_code_1(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("API_BASE_URL", "")
    monkeypatch.setattr("sys.argv", ["booktracker"])
    with pytest.raises(SystemExit) as exc:
        main()
    assert exc.value.code == 1


def test_cli_api_url_masks_token_and_saves_to_db(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    caplog: pytest.LogCaptureFixture,
) -> None:
    import httpx

    def handler(request: httpx.Request) -> httpx.Response:
        page = int(request.url.params.get("page", "1"))
        if page == 1:
            return httpx.Response(
                200,
                json={
                    "items": [
                        {
                            "title": "API Book",
                            "author": "API Author",
                            "pages": 220,
                            "category": "Sci-Fi",
                        }
                    ]
                },
            )
        return httpx.Response(200, json={"items": []})

    def fake_make_client(base_url: str, token: str = "") -> httpx.Client:
        headers = {"Authorization": f"Bearer {token}"} if token else {}
        return httpx.Client(
            transport=httpx.MockTransport(handler),
            base_url=base_url,
            headers=headers,
        )

    monkeypatch.setattr("booktracker.cli.make_client", fake_make_client)
    monkeypatch.setenv("API_TOKEN", "super_secret_token_4417")
    db_file = tmp_path / "api.db"
    monkeypatch.setattr(
        "sys.argv",
        ["booktracker", "--api-url", "http://api.test", "--db", str(db_file), "--log-level", "INFO"],
    )
    with caplog.at_level("INFO"):
        main()

    out = capsys.readouterr().out
    assert "Прочитано записів: 1" in out
    assert "Записано в базу: 1" in out
    assert "super_secret_token_4417" not in caplog.text
    assert "4417" in caplog.text


def test_cli_async_api_and_invalid_concurrency(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    import httpx

    async def handler(request: httpx.Request) -> httpx.Response:
        page = int(request.url.params.get("page", "1"))
        if page == 1:
            return httpx.Response(
                200,
                json={
                    "items": [
                        {"title": "Async Book 1", "author": "A1", "pages": 120, "category": "Sci-Fi"},
                        {"title": "Async Book 2", "author": "A2", "pages": 220, "category": "Fantasy"},
                    ],
                    "total": 2,
                    "per_page": 100,
                },
            )
        return httpx.Response(200, json={"items": [], "total": 2, "per_page": 100})

    def fake_make_async_client(
        base_url: str, token: str = "", concurrency: int = 10
    ) -> httpx.AsyncClient:
        return httpx.AsyncClient(
            transport=httpx.MockTransport(handler),
            base_url=base_url,
        )

    monkeypatch.setattr("booktracker.cli.make_async_client", fake_make_async_client)
    db_file = tmp_path / "async_api.db"
    monkeypatch.setattr(
        "sys.argv",
        [
            "booktracker",
            "--api-url",
            "http://api.test",
            "--async-api",
            "--concurrency",
            "4",
            "--db",
            str(db_file),
        ],
    )
    main()
    out = capsys.readouterr().out
    assert "Прочитано записів: 2" in out
    assert "Записано в базу: 2" in out

    # Некоректне значення concurrency
    monkeypatch.setattr(
        "sys.argv",
        ["booktracker", "--api-url", "http://api.test", "--async-api", "--concurrency", "0"],
    )
    with pytest.raises(SystemExit) as exc:
        main()
    assert exc.value.code == 1


