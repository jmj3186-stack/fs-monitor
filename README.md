# ⚡ 집단에너지 FS 모니터

전력거래소·기후에너지환경부 공고/고시, 집단에너지 관련 뉴스, SMP·국제유가를 10분마다 수집해
**대시보드(GitHub Pages)** 로 보여주고 새 글은 **텔레그램**으로 알려줍니다. PC를 꺼도 돌아갑니다.

| 할 일 | 위치 |
|---|---|
| 텔레그램 토큰·방 ID 입력 | Settings → Secrets and variables → Actions → `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID` |
| (선택) 법령 고시 감시 | 같은 곳에 `LAW_OC` (open.law.go.kr 가입 이메일의 @ 앞부분) |
| 텔레그램 연결 확인 | Actions → **텔레그램 테스트** → Run workflow |
| 즉시 수집 | Actions → **수집 및 알림** → Run workflow |
| 키워드·알림 규칙 변경 | `config.json` 편집 |

- 공고·공지, 법령·고시: 새 글마다 텔레그램 알림
- 뉴스: `alert_keywords` 포함 기사만 알림 (`notify_news` 를 `"all"` / `"none"` 으로 변경 가능)
- 매일 아침 오늘의 SMP 요약 1회
- 첫 수집 때는 기존 글을 기록만 하고 알림을 보내지 않습니다.
