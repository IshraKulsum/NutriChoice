/**
 * Interactive Build-a-Plate activity.
 * Supports drag-and-drop AND tap/click-to-select + keyboard controls.
 * Illustrates meal variety without calculating personal calorie/nutrient prescriptions.
 */

(function () {
  "use strict";

  const root = document.getElementById("build-a-plate-app");
  if (!root) return;

  const foodButtons = root.querySelectorAll("[data-plate-food]");
  const zones = root.querySelectorAll("[data-plate-zone]");
  const statusEl = document.getElementById("plate-status");
  const feedbackEl = document.getElementById("plate-feedback");
  const whyEl = document.getElementById("plate-why");
  const resetBtn = document.getElementById("plate-reset");

  let selectedFood = null;
  const placedGroups = new Map(); // group -> Set(food names)

  function clearSelectedHighlight() {
    foodButtons.forEach((btn) => btn.classList.remove("selected"));
  }

  function updateFeedback() {
    const filledCount = placedGroups.size;
    const totalSections = zones.length || 6;
    if (statusEl) {
      statusEl.textContent = `${filledCount} of ${totalSections} food groups explored`;
    }
    if (!feedbackEl || !whyEl) return;

    if (filledCount === 0) {
      feedbackEl.textContent =
        "Pick foods on the left (drag or tap a food, then tap a plate section) to explore a colourful meal!";
      whyEl.textContent =
        "Why variety matters: No single food gives everything a growing child needs. Mixing grains, pulses, vegetables, fruits, dairy, and healthy seeds/fats creates balanced daily meals.";
    } else if (filledCount < 3) {
      feedbackEl.textContent = `Nice start! You added ${filledCount} group(s). Try adding another colour or food group to your plate.`;
      whyEl.textContent =
        "Tip: Combining a staple grain (like rice or ragi) with a protein pulse (like moong dal) and a colourful vegetable makes an everyday balanced bowl.";
    } else if (filledCount < totalSections) {
      feedbackEl.textContent = `Looking vibrant! ${filledCount} of ${totalSections} food groups explored. Add a missing group (or tap any placed item on the plate to remove it).`;
      whyEl.textContent =
        "Different food groups work as a team: grains give energy, pulses and dairy help build strength, vegetables and fruits protect the body, and small healthy fats help absorb vitamins.";
    } else {
      feedbackEl.textContent =
        "Yay! You explored all 6 food groups on your learning plate—and remember clean drinking water alongside every meal!";
      whyEl.textContent =
        "Reminder: This game shows general variety ideas—actual portions and textures should always match a child's age and family/health worker guidance.";
    }
  }

  function addFoodToZone(foodName, foodGroup, zoneEl) {
    const targetGroup = zoneEl.getAttribute("data-plate-zone");
    const itemsHost = zoneEl.querySelector("[data-zone-items]");
    if (!itemsHost) return;

    if (foodGroup !== targetGroup) {
      if (feedbackEl) {
        feedbackEl.textContent = `${foodName} belongs to "${foodGroup}", not "${targetGroup}". Try placing it in the matching section!`;
      }
      return;
    }

    if (!placedGroups.has(targetGroup)) {
      placedGroups.set(targetGroup, new Set());
    }
    const groupSet = placedGroups.get(targetGroup);
    if (groupSet.has(foodName)) {
      if (feedbackEl) {
        feedbackEl.textContent = `${foodName} is already on your plate in ${targetGroup}!`;
      }
      return;
    }

    groupSet.add(foodName);
    const chip = document.createElement("button");
    chip.type = "button";
    chip.className = "tag tag-butter plate-placed-chip";
    chip.setAttribute("aria-label", `Remove ${foodName} from ${targetGroup}`);
    chip.title = `Click to remove ${foodName}`;
    chip.textContent = `${foodName} ✕`;
    chip.addEventListener("click", (event) => {
      event.stopPropagation();
      groupSet.delete(foodName);
      if (groupSet.size === 0) {
        placedGroups.delete(targetGroup);
      }
      chip.remove();
      updateFeedback();
      if (feedbackEl) {
        feedbackEl.textContent = `Removed ${foodName} from ${targetGroup}.`;
      }
    });
    itemsHost.appendChild(chip);

    selectedFood = null;
    clearSelectedHighlight();
    updateFeedback();
  }

  foodButtons.forEach((btn) => {
    const foodName = btn.getAttribute("data-plate-food");
    const foodGroup = btn.getAttribute("data-plate-group");

    btn.addEventListener("click", () => {
      // Tap/click selects or auto-places if user clicks twice / selects zone
      if (selectedFood && selectedFood.name === foodName) {
        const matchingZone = root.querySelector(`[data-plate-zone="${foodGroup}"]`);
        if (matchingZone) addFoodToZone(foodName, foodGroup, matchingZone);
        return;
      }
      selectedFood = { name: foodName, group: foodGroup };
      clearSelectedHighlight();
      btn.classList.add("selected");
      if (feedbackEl) {
        feedbackEl.textContent = `Selected "${foodName}". Now tap the matching section on the plate (or tap "${foodName}" once more to place it).`;
      }
    });

    btn.addEventListener("dragstart", (event) => {
      selectedFood = { name: foodName, group: foodGroup };
      if (event.dataTransfer) {
        event.dataTransfer.setData("text/plain", JSON.stringify(selectedFood));
      }
    });
  });

  zones.forEach((zone) => {
    zone.addEventListener("click", () => {
      if (!selectedFood) return;
      addFoodToZone(selectedFood.name, selectedFood.group, zone);
    });

    zone.addEventListener("keydown", (event) => {
      if ((event.key === "Enter" || event.key === " ") && selectedFood) {
        event.preventDefault();
        addFoodToZone(selectedFood.name, selectedFood.group, zone);
      }
    });

    zone.addEventListener("dragover", (event) => {
      event.preventDefault();
      zone.classList.add("drag-over");
    });

    zone.addEventListener("dragleave", () => {
      zone.classList.remove("drag-over");
    });

    zone.addEventListener("drop", (event) => {
      event.preventDefault();
      zone.classList.remove("drag-over");
      let payload = selectedFood;
      try {
        const raw = event.dataTransfer ? event.dataTransfer.getData("text/plain") : "";
        if (raw) payload = JSON.parse(raw);
      } catch (e) {
        // Use selectedFood fallback
      }
      if (payload) {
        addFoodToZone(payload.name, payload.group, zone);
      }
    });
  });

  if (resetBtn) {
    resetBtn.addEventListener("click", () => {
      placedGroups.clear();
      selectedFood = null;
      clearSelectedHighlight();
      zones.forEach((z) => {
        const host = z.querySelector("[data-zone-items]");
        if (host) host.innerHTML = "";
      });
      updateFeedback();
    });
  }

  updateFeedback();
})();
