# Analytics Client UI

Giao diện chat dành riêng cho PostgreSQL Analytics Agent. Trình duyệt chỉ gọi
Client Backend; backend kết nối tới Analytics MCP Server bằng Streamable HTTP.

## Kiến trúc

```text
Browser :8200
  -> Analytics Client Backend
  -> MCP http://127.0.0.1:8003/mcp
  -> Analytics Agent
  -> BigQuery read-only
```

## Chạy ứng dụng

### Terminal 1 - MCP Server

Tại thư mục `analytics_agent_mcp`:

```powershell
.\.venv\Scripts\python.exe -m src.mcp_server
```

### Terminal 2 - Client UI

```powershell
cd analytics_client_ui\backend
Copy-Item .env.example .env
..\..\.venv\Scripts\python.exe -m uvicorn app.main:app `
  --host 127.0.0.1 --port 8200 --reload
```

Mở `http://127.0.0.1:8200`.

## Cấu hình

File `backend/.env`:

```ini
APP_HOST=127.0.0.1
APP_PORT=8200
ANALYTICS_MCP_URL=http://127.0.0.1:8003/mcp
ANALYTICS_TIMEOUT_SECONDS=180
```

API key Gemini và cấu hình BigQuery nằm trong `.env` của Analytics Agent,
không được đưa vào client hoặc trình duyệt.

## Chức năng hiện tại

- Chat hỏi dữ liệu bằng tiếng Việt.
- Ba câu hỏi Analytics gợi ý.
- Hiển thị câu trả lời và bảng dữ liệu.
- Hiển thị thời gian xử lý trực tiếp và tổng thời gian trả lời.
- Mở rộng để xem SQL, parameters và cách tính.
- Lịch sử lưu trong localStorage của trình duyệt.
- Light/dark mode và giao diện responsive.
