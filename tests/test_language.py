from jarvis.brain.language import has_english, is_english, mixed_english


def test_english_sentence_is_flagged() -> None:
    assert has_english("I didn't close Teams. The command was blocked.")
    assert has_english("I don't know which file the user means. Ask.\n\n我不確定是哪個檔案。")


def test_names_and_commands_are_not_english() -> None:
    assert not has_english("Microsoft Teams 已經關掉了，主模型是 Claude Sonnet 5.5。")
    assert not has_english("請先執行 pip install pandas openpyxl 再試一次。")


def test_code_and_quotes_are_not_english() -> None:
    assert not has_english("你可以自己執行 `uv add requests --dev now please`。")
    assert not has_english("程式碼如下：\n```python\nprint('hello world from the script')\n```")
    assert not has_english("錯誤訊息是「Access is denied because the file is in use」。")
    assert not has_english('這首歌叫 "Fly Me to the Moon and Back"。')


def test_english_question_is_not_checked() -> None:
    assert is_english("What time is it in London?")
    assert not is_english("幫 jarvis 專案裝 requests 套件")
    assert not is_english("關掉 Chrome")
    assert not mixed_english("What time is it?", "It is three thirty in the afternoon now.")
    assert mixed_english("現在幾點", "It is three thirty in the afternoon now.")
