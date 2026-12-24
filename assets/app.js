/* 오늘의픽 (TodayPick) — minimal progressive enhancement */
(() => {
  "use strict";

  const status = document.getElementById("copy-status");
  const announce = (message) => {
    if (status) status.textContent = message;
  };

  document.querySelectorAll("[data-copy-url]").forEach((button) => {
    const defaultLabel = button.textContent;
    button.addEventListener("click", async () => {
      const url = button.getAttribute("data-copy-url") || window.location.href;
      let copied = false;
      try {
        if (navigator.clipboard && window.isSecureContext) {
          await navigator.clipboard.writeText(url);
          copied = true;
        }
      } catch (error) {
        copied = false;
      }
      if (!copied) {
        const input = document.createElement("textarea");
        input.value = url;
        input.setAttribute("readonly", "");
        input.className = "clipboard-fallback";
        document.body.appendChild(input);
        input.select();
        try {
          copied = document.execCommand("copy");
        } catch (error) {
          copied = false;
        }
        input.remove();
      }
      button.textContent = copied ? "복사됨 ✓" : "복사 실패";
      announce(copied ? "링크를 클립보드에 복사했어요." : "복사에 실패했어요. 주소창의 링크를 복사해 주세요.");
      window.setTimeout(() => {
        button.textContent = defaultLabel;
      }, 1800);
    });
  });

  const faqItems = Array.from(document.querySelectorAll(".faq-list details"));
  faqItems.forEach((item) => {
    item.addEventListener("toggle", () => {
      if (!item.open) return;
      faqItems.forEach((other) => {
        if (other !== item && other.open) other.open = false;
      });
    });
  });

  // 금일 입장 카운터 (홈 히어로) — KST 날짜 기준, 같은 탭에서는 하루 1번만 POST합니다.
  const visitBadge = document.querySelector("[data-visit-badge]");
  if (visitBadge) {
    const visitEndpoint = visitBadge.getAttribute("data-visit-endpoint") || "/api/visit";
    const visitToday = visitBadge.querySelector("[data-visit-today]");
    const visitTotal = visitBadge.querySelector("[data-visit-total]");
    const visitDayKey = (date) => {
      try {
        return new Intl.DateTimeFormat("en-CA", {
          timeZone: "Asia/Seoul", year: "numeric", month: "2-digit", day: "2-digit",
        }).format(date);
      } catch (error) {
        return "";
      }
    };
    const visitNumber = (value) => (Number.isFinite(value) ? value.toLocaleString("ko-KR") : "");
    const visitRequest = async (method) => {
      const response = await fetch(visitEndpoint, {
        method,
        credentials: "same-origin",
        cache: "no-store",
        headers: { Accept: "application/json" },
      });
      if (!response.ok) throw new Error("visit " + response.status);
      return response.json();
    };
    (async () => {
      try {
        let storageKey = "todaypick:visit:" + visitDayKey(new Date());
        let countedToday = false;
        try {
          countedToday = window.sessionStorage.getItem(storageKey) === "1";
        } catch (error) {
          countedToday = false;
        }
        const data = countedToday ? await visitRequest("GET") : await visitRequest("POST");
        if (!data || data.ok !== true) throw new Error("visit unavailable");
        const today = Number(data.today);
        const total = Number(data.total);
        if (!Number.isFinite(today) || !Number.isFinite(total)) throw new Error("visit invalid");
        if (data.date) {
          try {
            window.sessionStorage.setItem("todaypick:visit:" + data.date, "1");
          } catch (error) {
            /* 세션 저장소를 못 쓰면 서버 쿠키가 중복을 막습니다. */
          }
        }
        if (visitToday) visitToday.textContent = visitNumber(today);
        if (visitTotal) visitTotal.textContent = visitNumber(total);
        visitBadge.hidden = false;
      } catch (error) {
        // 집계 실패 시 조용히 숨김 (가짜 숫자를 보여 주지 않습니다).
        visitBadge.hidden = true;
      }
    })();
  }
})();
