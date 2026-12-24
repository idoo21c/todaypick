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
})();
