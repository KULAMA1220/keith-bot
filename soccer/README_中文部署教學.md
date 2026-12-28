# 五大聯賽統計分析 WhatsApp Bot 部署教學（3 步完成）

呢個資料夾已經幫你打包好完整嘅後端程式、預載 21 季統計數據（`hub_data.json`）、未來賽程（`fixtures.json`）同每日自動更新腳本。唔需要識寫 Code，跟住以下 3 步就用到：

## 第 1 步：上傳去 GitHub
1. 註冊／登入免費 GitHub 帳號（https://github.com）。
2. 撳 **New repository**，改名例如 `top5-whatsapp-bot`，揀 **Public** 或 **Private** 都可以。
3. 撳 **uploading an existing file**，將呢個 zip 解壓出嚟嘅所有檔案（包括 `app.py`、`hub_data.json`、`fixtures.json`、`requirements.txt`、`render.yaml`、`update_data.py`）一次過拖入去，撳 **Commit changes**。
   *(提示：之後想每日自動更新最新賽果，去 Repo 頂部 **Actions** 分頁撳啟用就得。)*

## 第 2 步：放上免費伺服器 Render
1. 去 https://render.com 用 GitHub 帳號登入。
2. 撳 **New +** → **Blueprint**（或 **Web Service**），揀啱啱嘅 `top5-whatsapp-bot` repo。
3. 部署完成後，你會得到一條免費網址，例如：`https://top5-whatsapp-bot.onrender.com`。
4. 測試是否成功：直接用瀏覽器開 `https://你的網址/query?q=英超`，見到五大聯賽統計回覆就代表成功！

## 第 3 步：接駁你部手機 WhatsApp（Twilio 免費沙盒）
1. 去 https://www.twilio.com 註冊免費帳號（毋須信用卡做測試）。
2. 進入控制台 → **Messaging** → **Try it out** → **Send a WhatsApp message**。
3. 用你手機 WhatsApp 掃畫面嘅 QR code，傳送指定 `join ...` 訊息完成配對。
4. 切換到 **Sandbox settings** 分頁，喺 **When a message comes in** 填入：
   `https://你的網址/webhook` （右邊維持 **POST**），撳 **Save**。
5. 搞掂！而家喺 WhatsApp 對話框直接傳：
   - `指令` → 睇說明
   - `英超` / `西甲` / `意甲` / `德甲` / `法甲` → 查聯賽大細指標
   - `高概率` 或 `高概率 7日` → 查跨聯賽 ≥62% 單項統計指標
   - `阿仙奴`（或任何隊名）→ 查詳細全場 + 半場入球及角球數據

> 注意：免費 Render 服務閒置 15 分鐘會自動休眠，第一次傳訊息可能需要等 20–30 秒左右喚醒；另外本 Bot 純粹提供歷史與統計模型數據查詢，並非投注建議。
