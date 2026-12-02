from jarvis.config import get_settings


def main() -> None:
    settings = get_settings()
    print(f"J.A.R.V.I.S. 啟動（主模型 {settings.main_model}，快速模型 {settings.fast_model}）")
    if settings.anthropic_api_key is None:
        print("警告：尚未設定 ANTHROPIC_API_KEY，請複製 .env.example 為 .env 並填入金鑰。")


if __name__ == "__main__":
    main()
