/**
 * Interactive Food Group Quiz & Food Match Game controllers.
 * Stores no personal information; supports mouse, touch, and keyboard navigation.
 */

(function () {
  "use strict";

  // 1. FOOD GROUP QUIZ (/learning/quiz)
  const quizDataEl = document.getElementById("quiz-data");
  const quizApp = document.getElementById("quiz-app");
  if (quizDataEl && quizApp) {
    let allQuestions = [];
    try {
      allQuestions = JSON.parse(quizDataEl.textContent || "[]");
    } catch (e) {
      allQuestions = [];
    }

    const topicButtons = document.querySelectorAll("[data-quiz-topic]");
    const progressEl = document.getElementById("quiz-progress");
    const scoreEl = document.getElementById("quiz-score");
    const topicTagEl = document.getElementById("quiz-topic-tag");
    const questionTextEl = document.getElementById("quiz-question-text");
    const optionsHost = document.getElementById("quiz-options");
    const feedbackBox = document.getElementById("quiz-feedback");
    const nextBtn = document.getElementById("quiz-next");
    const restartBtn = document.getElementById("quiz-restart");
    const questionStage = document.getElementById("quiz-stage");
    const resultStage = document.getElementById("quiz-result");
    const finalScoreEl = document.getElementById("quiz-final-score");
    const finalSummaryEl = document.getElementById("quiz-final-summary");

    let activeQuestions = [...allQuestions];
    let currentIdx = 0;
    let score = 0;
    let answered = false;

    const renderQuestion = () => {
      if (activeQuestions.length === 0) {
        if (questionTextEl) questionTextEl.textContent = "No questions available in this topic yet.";
        if (optionsHost) optionsHost.innerHTML = "";
        return;
      }

      if (questionStage) questionStage.style.display = "block";
      if (resultStage) resultStage.style.display = "none";

      const q = activeQuestions[currentIdx];
      answered = false;

      if (progressEl) progressEl.textContent = `Question ${currentIdx + 1} of ${activeQuestions.length}`;
      if (scoreEl) scoreEl.textContent = `Score: ${score}`;
      if (topicTagEl) topicTagEl.textContent = `${q.topic} · ${q.difficulty_label}`;
      if (questionTextEl) questionTextEl.textContent = q.question;
      if (feedbackBox) {
        feedbackBox.style.display = "none";
        feedbackBox.className = "note-box";
        feedbackBox.innerHTML = "";
      }
      if (nextBtn) nextBtn.style.display = "none";

      if (optionsHost) {
        optionsHost.innerHTML = "";
        const shuffledOptions = [...q.options];
        for (let i = shuffledOptions.length - 1; i > 0; i -= 1) {
          const j = Math.floor(Math.random() * (i + 1));
          [shuffledOptions[i], shuffledOptions[j]] = [shuffledOptions[j], shuffledOptions[i]];
        }
        q._renderedOptions = shuffledOptions;
        shuffledOptions.forEach((opt) => {
          const btn = document.createElement("button");
          btn.type = "button";
          btn.className = "quiz-option-btn";
          btn.textContent = opt.option_text;
          btn.addEventListener("click", () => handleAnswer(btn, opt, q));
          optionsHost.appendChild(btn);
        });
      }
    };

    const handleAnswer = (clickedBtn, selectedOpt, questionObj) => {
      if (answered) return;
      answered = true;

      const rendered = questionObj._renderedOptions || questionObj.options;
      const allBtns = optionsHost ? optionsHost.querySelectorAll("button") : [];
      allBtns.forEach((btn, idx) => {
        btn.disabled = true;
        const optData = rendered[idx];
        if (optData && optData.is_correct) {
          btn.classList.add("correct");
          btn.textContent = `✓ ${optData.option_text}`;
        }
      });

      const isRight = Boolean(selectedOpt.is_correct);
      if (isRight) {
        score += 1;
      } else {
        clickedBtn.classList.add("incorrect");
        clickedBtn.textContent = `✕ ${selectedOpt.option_text}`;
      }

      if (scoreEl) scoreEl.textContent = `Score: ${score}`;

      if (feedbackBox) {
        feedbackBox.style.display = "block";
        feedbackBox.className = isRight ? "note-box" : "note-box peach";
        feedbackBox.innerHTML = "";

        const heading = document.createElement("strong");
        heading.textContent = isRight ? "Great job! That is right." : "Good try! Here is the answer:";
        const exp = document.createElement("p");
        exp.textContent = questionObj.explanation;
        const src = document.createElement("p");
        src.className = "field-hint";
        src.style.marginTop = "6px";
        src.textContent = `Source: ${questionObj.source_note}`;

        feedbackBox.appendChild(heading);
        feedbackBox.appendChild(exp);
        feedbackBox.appendChild(src);
      }

      if (nextBtn) {
        nextBtn.textContent = currentIdx + 1 < activeQuestions.length ? "Next Question →" : "See Final Score →";
        nextBtn.style.display = "inline-flex";
        nextBtn.focus();
      }
    };

    if (nextBtn) {
      nextBtn.addEventListener("click", () => {
        if (currentIdx + 1 < activeQuestions.length) {
          currentIdx += 1;
          renderQuestion();
        } else {
          if (questionStage) questionStage.style.display = "none";
          if (resultStage) resultStage.style.display = "block";
          if (finalScoreEl) finalScoreEl.textContent = `You scored ${score} out of ${activeQuestions.length}!`;
          if (finalSummaryEl) {
            finalSummaryEl.textContent =
              score >= Math.ceil(activeQuestions.length * 0.7)
                ? "Pip the Pea is cheering for you! You know your food groups and safe habits well."
                : "Great effort exploring! Try another round or browse the Food Explorer to learn more.";
          }
        }
      });
    }

    const syncTopicButtons = (activeTopic) => {
      topicButtons.forEach((btn) => {
        const isActive = btn.getAttribute("data-quiz-topic") === activeTopic;
        btn.classList.toggle("active", isActive);
        btn.setAttribute("aria-pressed", String(isActive));
      });
    };

    const restartQuiz = (topicFilter) => {
      const normalized = topicFilter || "All";
      activeQuestions =
        normalized === "All"
          ? [...allQuestions]
          : allQuestions.filter((q) => q.topic === normalized);
      currentIdx = 0;
      score = 0;
      syncTopicButtons(normalized);
      renderQuestion();
    };

    if (restartBtn) {
      restartBtn.addEventListener("click", () => restartQuiz("All"));
    }

    topicButtons.forEach((btn) => {
      btn.addEventListener("click", () => {
        restartQuiz(btn.getAttribute("data-quiz-topic"));
      });
    });

    renderQuestion();
  }

  // 2. FOOD MATCH GAME (/learning/match)
  const matchApp = document.getElementById("food-match-app");
  if (matchApp) {
    const cards = matchApp.querySelectorAll("[data-match-card]");
    const buckets = matchApp.querySelectorAll("[data-match-bucket]");
    const feedback = document.getElementById("match-feedback");
    const counter = document.getElementById("match-counter");
    const resetBtn = document.getElementById("match-reset");

    let activeCard = null;
    let matchedCount = 0;

    const updateCounter = () => {
      if (counter) counter.textContent = `${matchedCount} of ${cards.length} foods matched`;
    };

    const setMatchFeedback = (className, heading, bodyText) => {
      if (!feedback) return;
      feedback.className = className;
      feedback.textContent = "";
      const strong = document.createElement("strong");
      strong.textContent = heading;
      const para = document.createElement("p");
      para.textContent = bodyText;
      feedback.appendChild(strong);
      feedback.appendChild(para);
    };

    const tryMatch = (cardEl, bucketEl) => {
      if (!cardEl || cardEl.getAttribute("data-matched") === "true") return;
      const expectedGroup = cardEl.getAttribute("data-match-group");
      const foodName = cardEl.getAttribute("data-match-name");
      const bucketGroup = bucketEl.getAttribute("data-match-bucket");
      const listHost = bucketEl.querySelector("[data-bucket-items]");

      if (expectedGroup === bucketGroup) {
        cardEl.setAttribute("data-matched", "true");
        cardEl.disabled = true;
        cardEl.classList.remove("selected");
        cardEl.style.opacity = "0.45";

        if (listHost) {
          const pill = document.createElement("span");
          pill.className = "tag tag-mint";
          pill.textContent = `✓ ${foodName}`;
          listHost.appendChild(pill);
        }

        matchedCount += 1;
        activeCard = null;
        updateCounter();

        setMatchFeedback(
          "note-box",
          "Match!",
          `${foodName} belongs to ${bucketGroup}. ${
            matchedCount === cards.length ? "Amazing — you matched every single food!" : "Pick the next food!"
          }`
        );
      } else {
        setMatchFeedback(
          "note-box peach",
          "Not quite!",
          `${foodName} doesn't go in ${bucketGroup}. Think about which food group it belongs to.`
        );
      }
    };

    cards.forEach((card) => {
      card.addEventListener("click", () => {
        if (card.getAttribute("data-matched") === "true") return;
        cards.forEach((c) => c.classList.remove("selected"));
        activeCard = card;
        card.classList.add("selected");
        setMatchFeedback(
          "note-box butter",
          `Selected: ${card.getAttribute("data-match-name")}`,
          "Now tap or click the matching food-group box on the right."
        );
      });

      card.addEventListener("dragstart", () => {
        activeCard = card;
      });
    });

    buckets.forEach((bucket) => {
      bucket.addEventListener("click", () => tryMatch(activeCard, bucket));
      bucket.addEventListener("keydown", (event) => {
        if ((event.key === "Enter" || event.key === " ") && activeCard) {
          event.preventDefault();
          tryMatch(activeCard, bucket);
        }
      });
      bucket.addEventListener("dragover", (event) => {
        event.preventDefault();
        bucket.classList.add("drag-over");
      });
      bucket.addEventListener("dragleave", () => bucket.classList.remove("drag-over"));
      bucket.addEventListener("drop", (event) => {
        event.preventDefault();
        bucket.classList.remove("drag-over");
        tryMatch(activeCard, bucket);
      });
    });

    if (resetBtn) {
      resetBtn.addEventListener("click", () => {
        matchedCount = 0;
        activeCard = null;
        cards.forEach((c) => {
          c.setAttribute("data-matched", "false");
          c.disabled = false;
          c.classList.remove("selected");
          c.style.opacity = "1";
        });
        buckets.forEach((b) => {
          const listHost = b.querySelector("[data-bucket-items]");
          if (listHost) listHost.innerHTML = "";
        });
        setMatchFeedback(
          "note-box",
          "Ready to play!",
          "Tap or drag a food card, then tap its food group."
        );
        updateCounter();
      });
    }

    updateCounter();
  }
})();
