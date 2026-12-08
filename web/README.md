# HIV 訪談工作台前端（C06）

React、TypeScript 與 Vite 開發骨架，包含個案與個管師入口、訪談列表，以及可切換的 mock／real API client。C01 共用契約尚未落地，因此 `src/api/contracts.ts` 是前端暫定、集中維護的 wire 對應；mock 僅提供介面流程資料，不代表正式 API 或醫療規則。

## 環境需求

- Node.js 20 或更新版本
- npm

## 安裝與啟動

```sh
cd web
npm install
npm run dev
```

預設使用可離線運作的 mock transport，資料存在瀏覽器 localStorage。mock 情境選單可檢視一般資料、空清單、服務失敗及中斷狀態；清除 `clinical-warrant.mock.v1` localStorage key 可重設資料。

## 檢查與建置

```sh
npm run typecheck
npm run build
npm run preview
```

## API 模式

建立 `web/.env.local` 後設定：

```dotenv
VITE_API_MODE=real
VITE_API_BASE_URL=http://localhost:8000
```

real 模式呼叫 `${VITE_API_BASE_URL}/api/v1`。未設定 `VITE_API_BASE_URL` 時使用同源路徑。前端設定不存放模型憑證。mock 與 real 共用 `InterviewApi` 介面及資料型別；後端契約尚未提供，實際欄位仍須依 C01/C05 對齊。

## 暫定 wire model

`contracts.ts` 集中定義六種資訊狀態、不同來源型別、每訊息唯一 `turn_id`、session revision、request ID、操作狀態、摘要主張與來源、獨立 review revisions。缺值使用 `null` 表示沒有提供值，不會自動轉成 `unknown`。後續 C07/C08 可由此新增操作畫面而不把歷程保存在 UI 狀態中；正式契約確認後再替換此 mapping。
