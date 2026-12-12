/**
 * NutriPal chat interface controller.
 * Supports both the floating drawer and the dedicated /nutripal page.
 * Conversations are kept strictly in browser memory (not persisted to SQLite).
 */

(function () {
  "use strict";

  const WELCOME_MESSAGE =
    "Hi! I'm NutriPal 🌱 Your friendly food learning companion. Ask me anything about food, nutrition, healthy meals, and ingredients!";
  const MAX_CHARS = 500;

  const csrfMeta = document.querySelector('meta[name="csrf-token"]');
  const csrfToken = csrfMeta ? csrfMeta.getAttribute("content") : "";

  const launcher = document.getElementById("nutripal-launcher");
  const drawer = document.getElementById("nutripal-drawer");
  const closeBtn = document.getElementById("nutripal-close");

  if (launcher && drawer) {
    const toggleDrawer = (open) => {
      drawer.classList.toggle("open", open);
      launcher.setAttribute("aria-expanded", String(open));
      if (open) {
        const input = drawer.querySelector("input[type='text']");
        if (input) input.focus();
      }
    };

    launcher.addEventListener("click", () => {
      toggleDrawer(!drawer.classList.contains("open"));
    });

    if (closeBtn) {
      closeBtn.addEventListener("click", () => toggleDrawer(false));
    }

    document.addEventListener("keydown", (event) => {
      if (event.key === "Escape" && drawer.classList.contains("open")) {
        toggleDrawer(false);
        launcher.focus();
      }
    });
  }

  /**
   * Safely render text with line breaks and strictly **bold** inline segments.
   * Never uses innerHTML or parses arbitrary HTML/URLs/Markdown.
   */
  function renderSafeFormattedText(targetEl, rawText) {
    const lines = String(rawText || "").split(/\r?\n/);
    lines.forEach((line, lineIdx) => {
      if (lineIdx > 0) {
        targetEl.appendChild(document.createElement("br"));
      }
      const parts = line.split(/(\*\*[^*]+\*\*)/g);
      parts.forEach((part) => {
        if (part.startsWith("**") && part.endsWith("**") && part.length > 4) {
          const strong = document.createElement("strong");
          strong.textContent = part.slice(2, -2);
          targetEl.appendChild(strong);
        } else if (part.length > 0) {
          targetEl.appendChild(document.createTextNode(part));
        }
      });
    });
  }

  function createMessageBubble(role, text, badgeText, links) {
    const wrapper = document.createElement("div");
    wrapper.className = `chat-bubble ${role}`;

    const body = document.createElement("div");
    renderSafeFormattedText(body, text);
    wrapper.appendChild(body);

    if (badgeText || (Array.isArray(links) && links.length > 0)) {
      const meta = document.createElement("div");
      meta.className = "chat-meta";

      if (badgeText) {
        const badge = document.createElement("span");
        badge.className = "tag tag-butter";
        badge.style.fontSize = "0.72rem";
        badge.textContent = badgeText;
        meta.appendChild(badge);
      }

      if (Array.isArray(links)) {
        links.forEach((item) => {
          if (item && item.url && item.title) {
            const anchor = document.createElement("a");
            anchor.href = item.url;
            anchor.textContent = `${item.title} →`;
            meta.appendChild(anchor);
          }
        });
      }

      wrapper.appendChild(meta);
    }

    return wrapper;
  }

  function initChatContainer(root) {
    const messagesBox = root.querySelector("[data-chat-messages]");
    const form = root.querySelector("[data-chat-form]");
    const input = form ? form.querySelector("input[type='text']") : null;
    const submitBtn = form ? form.querySelector("button[type='submit']") : null;
    const clearBtn = root.querySelector("[data-chat-clear]");
    const counterEl = root.querySelector("[data-chat-counter]");
    const promptChips = root.querySelectorAll("[data-chat-prompt]");

    if (!messagesBox || !form || !input) return;

    const updateCounter = () => {
      if (!counterEl) return;
      const len = input.value.length;
      counterEl.textContent = `${len} / ${MAX_CHARS}`;
      counterEl.classList.toggle("chat-counter-warn", len >= MAX_CHARS - 40);
    };

    const resetConversation = () => {
      messagesBox.innerHTML = "";
      messagesBox.setAttribute("aria-busy", "false");
      messagesBox.appendChild(
        createMessageBubble("bot", WELCOME_MESSAGE, "General Food Education", [])
      );
      updateCounter();
    };

    resetConversation();
    input.addEventListener("input", updateCounter);

    if (clearBtn) {
      clearBtn.addEventListener("click", () => {
        input.value = "";
        resetConversation();
        input.focus();
      });
    }

    const sendQuestion = async (rawQuestion) => {
      const question = rawQuestion.trim();
      if (!question) {
        messagesBox.appendChild(
          createMessageBubble("error", "Please enter a food or nutrition learning question.", "", [])
        );
        messagesBox.scrollTop = messagesBox.scrollHeight;
        return;
      }

      if (question.length > MAX_CHARS) {
        messagesBox.appendChild(
          createMessageBubble("error", `Please keep your question under ${MAX_CHARS} characters.`, "", [])
        );
        messagesBox.scrollTop = messagesBox.scrollHeight;
        return;
      }

      messagesBox.appendChild(createMessageBubble("user", question, "", []));
      input.value = "";
      updateCounter();

      const typingEl = createMessageBubble("bot", "NutriPal is thinking...", "", []);
      typingEl.setAttribute("data-typing", "true");
      messagesBox.appendChild(typingEl);
      messagesBox.setAttribute("aria-busy", "true");
      messagesBox.scrollTop = messagesBox.scrollHeight;

      const origBtnText = submitBtn ? submitBtn.textContent : "";
      if (submitBtn) {
        submitBtn.disabled = true;
        submitBtn.textContent = "Sending...";
      }
      input.disabled = true;

      try {
        const response = await fetch("/ask-nutripal", {
          method: "POST",
          headers: {
            "Content-Type": "application/json",
            "X-CSRFToken": csrfToken,
          },
          body: JSON.stringify({ question }),
        });

        let payload = {};
        try {
          payload = await response.json();
        } catch (parseErr) {
          payload = {};
        }

        typingEl.remove();

        if (!response.ok) {
          messagesBox.appendChild(
            createMessageBubble(
              "error",
              payload.error || "Unable to process your question right now. Please try again.",
              "",
              []
            )
          );
        } else {
          messagesBox.appendChild(
            createMessageBubble(
              "bot",
              payload.reply || "No answer returned.",
              payload.badge || "",
              payload.links || []
            )
          );
        }
      } catch (err) {
        typingEl.remove();
        messagesBox.appendChild(
          createMessageBubble(
            "error",
            "Connection error while reaching NutriPal. Check that the server is running and try again.",
            "",
            []
          )
        );
      } finally {
        messagesBox.setAttribute("aria-busy", "false");
        if (submitBtn) {
          submitBtn.disabled = false;
          submitBtn.textContent = origBtnText || "Send";
        }
        input.disabled = false;
        messagesBox.scrollTop = messagesBox.scrollHeight;
      }
    };

    form.addEventListener("submit", (event) => {
      event.preventDefault();
      sendQuestion(input.value);
    });

    promptChips.forEach((chip) => {
      chip.addEventListener("click", () => {
        const prompt = chip.getAttribute("data-chat-prompt") || "";
        sendQuestion(prompt);
      });
    });
  }

  document.querySelectorAll("[data-chat-root]").forEach(initChatContainer);
})();
