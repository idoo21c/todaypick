# 오늘의픽 (TodayPick) — Cloudflare Pages 정적 블로그

> 매일 아침, 쿠팡 파트너스 × 토스쇼핑 쉐어링크 가격을 나란히 비교해 사기 좋은 것만 고르는 데일리 픽

영삼 님 **개인 용돈벌이용** 프로젝트입니다. 칼렛바이오 / 칼렛소프트 / 마이마이미의 저장소·도메인·쿠팡 파트너스 ID·토스 계정과 **절대 섞지 않습니다**.

- 순수 HTML / CSS / JS + Python 표준 라이브러리만으로 빌드 (외부 의존성 0, 외부 폰트 요청 0)
- Cloudflare Pages에 그대로 올리면 배포 끝 (`Build command: python3 build.py`, `Output: dist`)
- 공정위·쿠팡 파트너스·토스쇼핑 쉐어링크 표기 규칙 기본 내장

---

## 1. 폴더 구조

```
today-pick-blog/
├── config.json                  # 브랜드·주소·문구·IndexNow 키 (한 곳에서 교체)
├── build.py                     # 정적 사이트 빌더 + 내장 검증기 (stdlib only)
├── README.md                   # 이 문서 (운영 매뉴얼)
├── .gitignore                  # dist/ 등 제외
├── content/
│   ├── posts/                  # 발행 글만 (status: published)
│   ├── _archive/
│   │   └── 2026-12-24-sample-year-end-cleaning-humidifier.json  # 샘플 초안 보관(빌드 제외)
│   └── pages/
│       ├── about.json           # /about/
│       ├── disclosure.json      # /disclosure/  (제휴 고지)
│       └── privacy.json         # /privacy/
├── templates/
│   ├── post-template.json       # 새 글 작성용 JSON 뼈대
│   └── multichannel-post.md     # 쇼츠·클립·스레드·지식iN 확산 템플릿
├── assets/
│   ├── style.css                # 시스템 폰트 기반 반응형 스타일 (외부 요청 0)
│   ├── app.js                   # 링크 복사 + FAQ 아코디언 (1.8KB)
│   ├── favicon.svg
│   └── img/
│       ├── og-default.png       # 1200×630 OG 이미지
│       ├── sample-card-cleaner.svg
│       └── sample-card-humidifier.svg
├── static/
│   └── _headers                 # Cloudflare Pages 보안·캐시 헤더
└── dist/                        # 빌드 결과 (자동 생성, Cloudflare 배포 폴더)
```

### 생성되는 페이지·파일

| 경로 | 내용 |
| --- | --- |
| `/` | 홈 (히어로, 4개 카테고리, 최신 픽, 운영 원칙) |
| `/deals/`, `/best/`, `/steady/`, `/season/` | 오늘만 특가 · 베스트 · 스테디 · 시즌 픽 |
| `/p/<slug>/` | 개별 포스트 (대가성 배너·가격 비교표·FAQ·관련 글) |
| `/about/`, `/disclosure/`, `/privacy/` | 소개 · 제휴 고지 · 개인정보처리방침 |
| `/404.html` | 404 페이지 |
| `/sitemap.xml`, `/rss.xml`, `/feed.json`, `/llms.txt`, `/robots.txt` | 검색·피드·AI 크롤러용 |
| `_headers` | Cloudflare Pages 헤더 설정 |

**JSON-LD**: 모든 페이지에 `WebSite`, 홈·카테고리·포스트에 `ItemList`, 포스트에 `Article`·`FAQPage`·`BreadcrumbList`, OG/Twitter Card, `canonical` 자동 삽입.
**초안(`status: draft`)**: 공개 빌드(dist)에서 완전히 제외됩니다(홈·카테고리·`dist/p/`·sitemap·RSS·feed.json 미포함). 원본은 `content/_archive/`에 보관합니다.

---

## 2. 빠른 시작

```bash
cd today-pick-blog
python3 build.py                 # dist/ 생성 + 자동 검증
python3 -m http.server 8787 --directory dist   # 로컬 미리보기 → http://localhost:8787
```

`build.py`는 빌드 직후 자동으로 다음을 검사하고 하나라도 실패하면 exit code 1로 끝납니다.

- 필수 산출물 누락 여부 (HTML·피드·robots·llms·sitemap·에셋)
- HTML 태그 짝 불일치, `<h1>` 1개, title/description/OG/Twitter/canonical
- 빈 링크·깨진 내부 링크·깨진 리소스
- 제휴 링크의 `rel="sponsored noopener noreferrer" target="_blank"` 누락
- 제휴 글 본문 하단 대가성 문구 위치 (작은 회색 안내, 상단 배너 없음)
- JSON-LD 파싱, sitemap·RSS XML 파싱, feed.json 파싱
- 초안 글이 sitemap·RSS·feed.json에 새는지 여부
- 외부 폰트(`fonts.googleapis` / `@import`) 포함 여부

### 샘플 글 링크 교체 위치

`content/posts/2026-12-24-sample-year-end-cleaning-humidifier.json`의 두 상품에 있는

- `https://link.coupang.com/PLACEHOLDER`
- `https://sharelink.toss.im/PLACEHOLDER`

를 **본인 개인(비사업자) 계정**에서 발급받은 실제 링크로 바꾸고, 상품명·가격·배송·평점·링크를 실제 값으로 채운 뒤 `"status": "draft"` → `"published"`로 변경하세요.

---

## 3. `config.json` — 여기서 한 번에 교체

| 키 | 기본값 | 설명 |
| --- | --- | --- |
| `siteName` | `"오늘의픽"` | 헤더·푸터·제목·JSON-LD에 쓰이는 사이트명 |
| `siteNameEn` | `"TodayPick"` | 영문 병기 (헤더 작은 글씨, `alternateName`) |
| `brandName` | `"오늘의픽 (TodayPick)"` | 제목·OG `site_name`·푸터 등 전체 브랜드명 |
| `siteUrl` | `"https://todaypick.example"` | **플레이스홀더**입니다. 도메인 확정 후 실제 주소로 교체 (끝 `/` 없이) |
| `tagline` | | 홈 히어로·제목·소개 문구 |
| `description` | | 사이트 기본 설명 (OG·JSON-LD·피드) |
| `contactEmail` | `"contact@todaypick.example"` | 소개·개인정보처리방침 문의 주소 (실제 메일로 교체) |
| `disclosureText` | *(공정위 표준 문구)* | 모든 제휴 글 본문 하단 고지 + 푸터 + 고지 페이지에 자동 삽입. 아래 문구를 유지하세요. |
| `coupangChannelNote` | | 제휴 고지 페이지의 쿠팡 파트너스 채널 안내. 실제 채널명으로 교체 |
| `tossNote` | | 제휴 고지 페이지의 토스쇼핑 쉐어링크 안내. 비사업자 개인 계정·원천세 기준 반영 |
| `indexNowKey` | `"REPLACE_WITH_INDEXNOW_KEY"` | 실제 키(8~128자 영문·숫자·`-`·`_`)를 넣으면 빌드 시 `dist/<key>.txt` 자동 생성. 플레이스홀더면 미생성 |
| `ogImage` | `/assets/img/og-default.png` | 기본 OG 이미지 경로 (1200×630) |
| `categories` / `categoryOrder` | 4개 카테고리 | 이름·설명·대표색. 카테고리를 바꾸면 네비·홈·sitemap에 자동 반영 |

> `disclosureText` 기본값(그대로 유지 권장):
> `이 게시물은 쿠팡 파트너스 및 토스쇼핑 쉐어링크 활동의 일환으로, 이에 따른 일정액의 수수료를 제공받습니다.`

---

## 4. 글 쓰기 (데일리 1편)

1. `templates/post-template.json`을 복사해 `content/posts/YYYY-MM-DD-영문-slug.json`으로 저장
2. `slug`는 영소문자·숫자·`-`만 사용 (URL `/p/<slug>/`가 됩니다)
3. `category`는 `deals` / `best` / `steady` / `season` 중 하나
4. 아래 필드를 채웁니다.

| 필드 | 필수 | 설명 |
| --- | --- | --- |
| `slug` | ✅ | 고유 URL 슬러그 |
| `title` | ✅ | H1 제목 (검색 키워드 + 상품명) |
| `description` | ✅ | 메타 description / 카드 요약 (120자 내외) |
| `status` | ✅ | `"draft"` 또는 `"published"` |
| `category` | ✅ | `deals` · `best` · `steady` · `season` |
| `publishedAt` / `updatedAt` | ✅ | ISO 8601 (`2026-12-24T09:00:00+09:00`) |
| `affiliate` | ✅ | `true`면 본문 하단 대가성 고지 자동 삽입 |
| `summaryPoints` | 권장 | "한눈에 보기" 박스 목록 |
| `intro` | 권장 | 도입 문단 배열 |
| `products[]` | 제휴 글 ✅ | 상품별 쿠팡/토스 가격·배송·평점·혜택·장단점·추천 대상·링크 |
| `sections[]` | 권장 | `heading` / `paragraph` / `list` / `callout` 블록 |
| `faq[]` | 권장 | Q&A → FAQ 아코디언 + `FAQPage` JSON-LD |
| `imageSource` | ✅ | `self-made-card`(자체 제작 카드) 또는 `original-thumbnail`(원본 그대로) |
| `imageNote` | 권장 | 이미지 출처·편집 금지 안내 (상품 카드 하단에 표시) |

5. `python3 build.py` → `PASS` 확인 → 커밋·배포

### 상품 이미지 가이드 (중요)

- **토스쇼핑 상품 원본 이미지는 크롭·합성·편집 금지**입니다.
- 방법 ①: 원본 썸네일을 **편집 없이 그대로** 사용
- 방법 ②: `assets/img/sample-card-*.svg`처럼 **오늘의픽이 직접 만든 비교 카드 / 텍스트 UI** 사용 (권장)
- 상품 카드마다 HTML 주석으로 이미지 가이드 체크가 자동 삽입됩니다.

### v2 고자극 상품 카드 — JSON 선택 필드 (넣으면 자동 렌더)

| 위치 | 필드 | 효과 |
| --- | --- | --- |
| 글 | `heroHeadline` | 홈 히어로 `<h1>` 훅 (`**강조 문구**` 지원). 없으면 `title` 사용 |
| 글 | `coverImage` / `coverAlt` / `coverImagePos` | 홈 히어로·홈/카테고리 카드·포스트 상단의 풀블리드 커버 이미지 |
| 글 | `coverBadges` | 카드·커버 코너 배지 (예: `🔥 최대 3,000원 차`, `⚡ 비교 필수`). 없으면 가격차로 자동 생성 |
| 글 | `seoTitle` | `<title>`·`og:title` 용 제목 (H1 `title`과 분리) |
| 글 | `ogImage` | 1200×630 OG 이미지 (없으면 `coverImage` → `config.ogImage`) |
| 상품 | `image` / `imageAlt` / `imagePos` | 풀블리드 상품 비주얼 히어로 + 좌상단 카테고리/배지 + 우하단 가격차 펀치 배지(`토스 -3,000원 승!`) |
| 상품 | `category` | 히어로 좌상단 카테고리 칩 |
| 상품 | `featureHighlights` | 3칸 특징 타일 `[{icon, value, punch}]` — icon은 `bolt` `filter` `clock` `drop` `moon` `cube` `wind` `battery` `sound` `shield` `spark` 또는 이모지 |
| 상품 | `buyReasons` | "왜 지금 사야 하나" 펀치 박스 체크 포인트 (최대 4개) |
| 상품 | `skipFor` | "이런 분은 패스!" 대표 문구 (`cons`가 그 아래 목록으로 표시) |
| 상품 | `recommendedFor` | "딱 이런 분만!" 대표 문구 (`pros`가 그 아래 목록으로 표시) |
| 상품 | `coupang.fast` / `toss.fast` | 배송 문구에 `로켓·내일·당일·새벽`이 없을 때도 `⚡ 내일 도착` 칩을 켜고 끔 (`로켓직구`처럼 익일 보장이 아닌 배송은 `false`로 끔) |
| 상품 | `coupang.priceNote` / `toss.priceNote` | 가격이 `null`일 때 `—` 대신 표시할 문구 (예: `토스 앱에서 실시간가 확인`) |
| 상품 | `coupang.name` / `toss.name` | 좌우 승패 카드에 해당 채널의 상품명을 한 줄로 표시 (채널별 상품이 다를 때) |
| 글 | `compareTitle` / `compareLead` | 비교 섹션 제목·안내문 재정의 (기본값: `쿠팡 vs 토스, 누가 더 싼가?`) |

- 가격 비교 막대와 `🏆 최저가` / `펀치 배지`는 `coupang.price`·`toss.price`만으로 자동 계산됩니다.
- 전체 비교표(할인·배송·평점·혜택)는 기본 접힘 `<details>`로 내려가고, 구매 버튼은 좌우 승패 카드에만 들어갑니다(제휴 링크 수 = 상품당 2개 유지).
- 인라인 `style`(바 너비·object-position)을 쓰므로 `static/_headers` CSP의 `style-src`에 `'unsafe-inline'`이 포함되어 있습니다.

---

## 5. 공정위·쿠팡·토스 약관 준수 기본 내장

| 항목 | 자동 처리 |
| --- | --- |
| 대가성 문구 | `affiliate: true` 글의 **본문 하단**에 작은 회색 텍스트로 삽입. 문구: `이 게시물은 쿠팡 파트너스 및 토스쇼핑 쉐어링크 활동의 일환으로, 이에 따른 일정액의 수수료를 제공받습니다.` |
| 제휴 링크 속성 | `link.coupang.com` / `sharelink.toss.im` / `toss.shopping` 링크는 자동으로 `rel="sponsored noopener noreferrer" target="_blank"` + `data-affiliate="true"` 처리 (본문 마크다운 링크 포함 후처리) |
| 이미지 원칙 | 상품 카드 HTML 주석 + `imageNote` 노출 + 고지 페이지에 명시 |
| 가격 비교표 | 제품별 **쿠팡가 vs 토스가**, 정가·할인율, 배송(로켓/무료배송), 평점, 혜택, 구매 버튼 |
| 장단점·추천 대상 | 상품별 장점 / 단점 / 이런 분께 추천 3분할 카드 |
| FAQ 아코디언 | `<details>` 네이티브 아코디언 + `FAQPage` JSON-LD |
| 가격 변동 고지 | 비교 섹션·FAQ·푸터에 자동 문구 |
| 초안 보호 | `status: draft` → 공개 빌드(dist)에서 제외(페이지·목록·피드 미생성) |

### 글 쓸 때 지켜야 할 것

- 상품 설명 **복붙 금지** — 내 말로 장점·단점·추천 대상 작성
- 가격·배송·재고는 **작성 시점** 명시, 과장·단정 금지
- 가짜 후기·가짜 수익 수치·허위 정보 금지
- 외부 채널(카페·커뮤니티·지식iN·카톡)에 **제휴 링크 직접 게시 금지** → 본진 블로그 URL만 안내

---

## 6. 멀티채널 확산

`templates/multichannel-post.md`에 바로 복사해 쓰는 템플릿이 있습니다.

- **유튜브 쇼츠**: 15~30초 대본 (0~3초 훅 → 가격 비교 컷 → 장단점 → 추천 대상 → 블로그 CTA)
- **네이버 클립**: 9:16 세로 4컷 구성 + 캡션
- **Threads**: 1~2문장 훅(본문엔 링크 없음) → **첫 댓글에 블로그 링크**
- **지식iN**: 비홍보 답변 3~5문장 (링크·제휴 금지)

모든 외부 채널 게시물에도 채널 규칙에 맞게 대가성 문구를 표시합니다.

---

## 7. GitHub → Cloudflare Pages 연결 (영삼 님 몫 · 3단계)

> 저장소 생성·첫 푸시는 영삼 님 계정에서 직접 진행합니다. (브랜드명은 `오늘의픽 (TodayPick)`으로 확정, 저장소명·공개 범위는 아래 3번 항목에서 결정)

**1단계 · GitHub 새 저장소 만들기 (회사 저장소와 분리)**
- 저장소: `idoo21c/todaypick` (Public, 생성·첫 푸시 완료)
- 공개(Public) / 비공개(Private) 여부 선택 (비공개여도 Cloudflare Pages 연결은 가능)
- 로컬에서 푸시:

```bash
cd today-pick-blog
git init
git add .
git commit -m "chore: 오늘의픽 Cloudflare Pages 스캐폴드"
git branch -M main
git remote add origin https://github.com/idoo21c/todaypick.git
git push -u origin main
```

*(`dist/`는 커밋하지 않고 Cloudflare가 빌드하도록 `.gitignore`에 `dist/` 추가를 권장합니다.)*

**2단계 · Cloudflare Pages 프로젝트 연결**
1. Cloudflare 대시보드 → **Workers & Pages → Create → Pages → Connect to Git**
2. GitHub 계정 인증 후 `idoo21c/todaypick` 저장소 선택
3. 프로젝트 이름(예: `todaypick`) 입력

**3단계 · 빌드 설정 & 배포**
- Framework preset: `None`
- Build command: `python3 build.py`
- Build output directory: `dist`
- 환경변수: 없음
- **Save and Deploy** → `https://<프로젝트>.pages.dev` 자동 생성
- 도메인 확정 후: Pages → Custom domains에서 연결하고 `config.json`의 `siteUrl`을 실제 도메인으로 바꿔 다시 커밋
- (선택) Cloudflare에서 `*.pages.dev` 비노출·리디렉션 설정, Search Console/Bing Webmaster Tools에 sitemap 등록

**도메인·유료 결제는 하지 않았습니다.** 도메인 구매는 영삼 님 결정 후 직접 진행하세요.

---

## 8. 토스쇼핑 쉐어링크 비사업자(개인) 가입 체크리스트

> 회사(법인) 계정·쿠팡 파트너스 회사 ID와 **완전히 분리**된 개인 계정으로 진행합니다.

- [ ] **개인(비사업자)** 명의로 토스쇼핑 쉐어링크 가입 (사업자번호 없는 개인 계정)
- [ ] 본인 명의 휴대폰·신분증 인증, 주민등록 정보 일치 확인
- [ ] 정산 계좌: **본인 명의 개인 계좌** 등록 (법인·회사 계좌 금지)
- [ ] 쿠팡 파트너스도 동일하게 **개인(비사업자) 계정**으로 가입·채널 등록 (기존 회사 계정과 분리)
- [ ] 채널 등록: 오늘의픽 블로그 도메인 확정 후 등록 (미등록 채널 활동은 부정행위·수익 제한 위험)
- [ ] 2027년 1월 지급분부터 **비사업자 원천세 2.2%** 적용 예정 → 정산명세서·공지에서 실제 세율 확인
- [ ] 기타소득 원천징수영수증 보관, 연간 수익 규모 커지면 사업자 전환·종합소득세 신고를 세무사와 상담
- [ ] 실제 발급 링크는 `content/posts/*.json`의 `PLACEHOLDER`에 교체하고, `config.json`의 `coupangChannelNote`·`tossNote`에 실제 채널명 반영
- [ ] 정산 입금 알림 설정

---

## 9. 데일리 발행 루틴 (하루 1편)

1. **소재 선정 (10분)**: 오늘 특가·베스트·시즌 검색 키워드 3~5개 → 쿠팡/토스 같은 상품 2종 확인
2. **가격 확인**: 쿠팡 판매가·배송 / 토스 판매가·배송 / 정가·쿠폰·평점 (작성 시점 기록)
3. **글 작성**: `templates/post-template.json` 복사 → 실제 데이터 입력 → `status: published`
4. **이미지**: 자체 제작 비교 카드(SVG/PNG) 또는 원본 그대로만 사용
5. **빌드·검증**: `python3 build.py` → `PASS` 확인 → 커밋·푸시 (Cloudflare 자동 배포)
6. **확산**: `templates/multichannel-post.md`로 쇼츠·클립·스레드·지식iN 재가공
7. **다음 날 기록**: 유입 키워드·제휴 클릭·반응 좋은 채널 1곳을 다음 편에서 강화

### IndexNow · 검색엔진 소유확인

- **IndexNow**: `config.json`의 `indexNowKey`(32자 hex, 현재 발급 완료)로 빌드하면 `dist/<key>.txt`가 자동 생성됩니다. 배포 후 `https://todaypick.idoo21c-64e.workers.dev/<key>.txt`가 200이면 키 소유가 증명되며, `https://api.indexnow.org/indexnow`에 `{host, key, keyLocation, urlList}`를 POST해 새 URL을 즉시 통보할 수 있습니다.
- **소유확인 메타 태그**: `config.json`의 `googleSiteVerification` / `naverSiteVerification`에 Search Console·네이버 서치어드바이저가 준 값만 넣으면 모든 페이지 `<head>`에 `<meta name="google-site-verification" ...>` / `<meta name="naver-site-verification" ...>`가 자동 출력됩니다. 빈 값이면 출력되지 않습니다.
- **Cloudflare Web Analytics**: `config.json`의 `cloudflareWebAnalyticsToken`(32자 hex)이 비어 있지 않으면 모든 HTML의 `</body>` 직전에 `https://static.cloudflareinsights.com/beacon.min.js` 비콘(`data-cf-beacon='{"token": "..."}'`)이 자동 삽입됩니다. 빈 값이면 출력되지 않으며, `static/_headers` CSP의 `script-src`에 `https://static.cloudflareinsights.com`, `connect-src`에 `https://cloudflareinsights.com`이 허용되어 있어야 합니다.
- **금일 입장 카운터 (`/api/visit`)**: 홈 히어로의 `오늘 입장 N명 · 누적 N명` 배지는 `src/worker.js`(Cloudflare Worker)가 KV `TODAYPICK_STATS`에 **KST(Asia/Seoul) 날짜별**로 저장한 실제 방문자 수를 `assets/app.js`가 읽어 표시합니다. `POST /api/visit`만 금일·누적을 +1하며(같은 방문자는 하루 1번: `tp_visit_day` 쿠키 → IP+UA SHA-256 `seen` 키 → `sessionStorage` 순서로 중복 최소화), `GET /api/visit`은 조회만 합니다. `wrangler.jsonc`의 `main`·`kv_namespaces(TODAYPICK_STATS)`·`assets.run_worker_first: ["/api/*"]`로 `/api/*`만 워커가 먼저 처리하고 나머지 정적 자산 서빙은 그대로입니다. KV·워커 응답이 실패하면 배지는 조용히 숨겨집니다(가짜 숫자를 채우지 않음). 저장 형식: `visitor_stats_v1 = {"date":"YYYY-MM-DD","today":N,"total":N}` (금일은 날짜가 바뀌면 자동 0으로 리셋, 누적은 유지).

---

## 10. 현재 스캐폴드 검증 요약

`python3 build.py` 실행 결과 (샘플 초안 1편 포함):

- 생성 파일 **22개**, 총 약 **205 KB** (HTML 10페이지 약 98 KB 포함)
- 제휴 링크 **4개**(쿠팡 2 + 토스 2) 모두 `rel="sponsored noopener noreferrer" target="_blank"` 통과 — 전부 `PLACEHOLDER` 자리표시자
- 내부 링크/리소스 **199개** 검사, 깨진 링크 **0건**
- JSON-LD **19블록** (`WebSite`, `Article`, `ItemList`, `FAQPage`, `BreadcrumbList`) 파싱 오류 0
- 대가성 문구: 제휴 글 1/1 **본문 하단** 확인
- `sitemap.xml` 8 URL · `rss.xml` 0건 · `feed.json` 0건 (샘플 초안은 `draft`라서 제외. `published`로 바꾸면 자동 포함)
- IndexNow 키 파일: 미생성 (자리표시자)
- **검증 결과: PASS — 오류 0건**

---

## 11. 영삼 님이 결정·입력할 것

1. **도메인·`siteUrl` 확정**: `https://todaypick.example`을 실제 도메인으로 교체 (도메인 구매는 영삼 님 몫) + GitHub 저장소명·공개 여부 확정 후 Cloudflare Pages 연결
2. **개인 계정 가입·링크 발급**: 토스쇼핑 쉐어링크 비사업자(개인) 가입, 쿠팡 파트너스 개인 계정 링크 발급 → `PLACEHOLDER` 교체, `coupangChannelNote`·`tossNote`·`contactEmail` 실제 값 반영
3. **첫 실제 글 데이터**: 오늘의 첫 상품 2종(또는 1종)의 실제 상품명·가격·배송·평점·링크·이미지(자체 제작 카드 또는 원본 그대로)를 주시면 샘플 초안을 실제 글로 교체 후 `published`로 발행
