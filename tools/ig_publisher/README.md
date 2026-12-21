# IG 發文工具

用 Instagram 官方的 Content Publishing API 直接發 Reel，取代 Metricool。每 24 小時上限 100 則，沒有月費。

## 它怎麼運作

1. 每支 Reel 在 `queue/` 放一個 JSON 檔，寫好發布時間、影片、封面、文案和第一則留言。
2. GitHub Actions 每天台灣時間 09:40 啟動，等到 `publish_at` 那一刻才發布，所以不受 GitHub 排程延遲影響。
3. 發布後把結果（貼文連結）寫進 `queue/published/`，同一支不會發第二次。發布前還會比對帳號最近的貼文，文案相同就跳過。
4. 超過預定時間 6 小時還沒發的，不會補發，只會標成 missed 讓工作流程失敗，避免半夜突然發文。

## 佇列檔格式

`queue/2026-12-22_axolotl.json`

```json
{
  "publish_at": "2026-12-22T10:00:00+08:00",
  "video": "ep35/ep35_axolotl.mp4",
  "cover": "ep35/ep35_cover.jpg",
  "caption": "第一行英文事實句...\n\n#evolution #animalfacts #pixelart ...",
  "first_comment": "二選一問題"
}
```

影片和封面必須已經在 `main` 分支上，Instagram 會從 GitHub 的公開網址抓檔。封面只收 JPEG。

## 做不到的事

- 置頂留言：API 可以留言，但不能置頂，要手動按。
- 限動投票貼紙：API 發的限動不支援投票、連結、地點貼紙，限動仍要手動發。
- 修改已發布貼文的封面或影片。

## 一次性設定

1. Instagram 帳號要是專業帳號（創作者或商業）。
2. 到 [developers.facebook.com](https://developers.facebook.com/) 建一個 App，加入 Instagram 產品，選「API setup with Instagram login」。
3. 在該頁把 IG 帳號加進來並產生存取權杖，權限要有 `instagram_business_basic`、`instagram_business_content_publish`、`instagram_business_manage_comments`。App 留在開發模式即可，發自己的帳號不需要送審。
4. 到這個 repo 的 Settings、Secrets and variables、Actions，新增 secret `IG_ACCESS_TOKEN`，貼上權杖。權杖不要貼到聊天或任何檔案裡。
5. 到 Actions 頁手動執行「Publish Instagram Reel」，保持 Dry run 勾選，確認流程通過。

權杖有效期 60 天，到期前要更新（`igpub.py refresh-token` 可以延長）。Meta 後台的畫面可能和上面的描述略有不同。

## 指令

```bash
export IG_ACCESS_TOKEN=...
python tools/ig_publisher/igpub.py check                 # 驗證權杖、看今日額度
python tools/ig_publisher/igpub.py validate              # 檢查佇列檔，不連 Instagram
python tools/ig_publisher/igpub.py run-due --dry-run     # 看現在會發哪些
python tools/ig_publisher/igpub.py publish --video ep34/ep34_octopus_bi.mp4 \
    --cover ep34/cover.jpg --caption-file caption.txt --dry-run
```

## MCP

`mcp_server.py` 把同一套功能包成 MCP 工具（`check_account`、`list_queue`、`publish_reel`、`recent_posts`），給 Claude 桌面版或 Claude Code 用：

```json
{
  "mcpServers": {
    "ig-publisher": {
      "command": "python3",
      "args": ["/path/to/how-it-evolved-media/tools/ig_publisher/mcp_server.py"],
      "env": { "IG_ACCESS_TOKEN": "..." }
    }
  }
}
```

需要先 `pip install "mcp>=2"`。`publish_reel` 預設是 dry run。

## 測試

```bash
cd tools/ig_publisher && python -m unittest
```

測試用本機假的 API，不會連到 Instagram。
