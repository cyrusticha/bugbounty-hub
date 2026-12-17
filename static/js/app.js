// Project JavaScript. All behaviour lives in static files like this one:
// no inline <script> code, no onclick-style attributes and no javascript: links.
// Behaviour is wired with addEventListener on elements marked with data- attributes.
"use strict";

// Practice Journey (progressive enhancements; every page works without them).
document.addEventListener("DOMContentLoaded", function () {
  // After a check, move focus to the result so screen readers hear it.
  var result = document.querySelector("[data-journey-result]");
  if (result) {
    result.focus();
  }

  // Changing an answer dims the feedback that belonged to the old answer.
  document.querySelectorAll("[data-journey-question]").forEach(function (question) {
    question.addEventListener("change", function () {
      var feedback = question.querySelector("[data-journey-feedback]");
      if (feedback) {
        feedback.classList.add("is-stale");
      }
    });
  });

  // Report self-check: a live count. Nothing is saved or sent.
  document.querySelectorAll("[data-journey-tips]").forEach(function (tips) {
    var boxes = tips.querySelectorAll("[data-journey-check]");
    var output = tips.querySelector("[data-journey-check-count]");
    if (!output || !boxes.length) {
      return;
    }
    var update = function () {
      var ticked = Array.prototype.filter.call(boxes, function (box) { return box.checked; }).length;
      output.textContent = ticked === boxes.length
        ? "All " + boxes.length + " checks ticked. Ready when you are."
        : ticked + " of " + boxes.length + " checks ticked.";
    };
    boxes.forEach(function (box) { box.addEventListener("change", update); });
    update();
  });
});

// Coaching templates in triage: choosing one fills the editable reason box
// (and the matching status, when that change is allowed). Nothing is saved
// until the owner submits the status form.
document.addEventListener("DOMContentLoaded", function () {
  document.querySelectorAll("[data-coaching-target]").forEach(function (picker) {
    var reason = document.getElementById(picker.getAttribute("data-coaching-target"));
    var status = document.getElementById(picker.getAttribute("data-coaching-status"));
    var message = picker.parentNode.querySelector("[data-coaching-status-message]");
    if (!reason) {
      return;
    }
    picker.addEventListener("change", function () {
      var option = picker.options[picker.selectedIndex];
      var body = option && option.getAttribute("data-body");
      if (!body) {
        return;
      }
      var existing = reason.value.trim();
      reason.value = existing ? existing + "\n\n" + body : body;
      var wanted = option.getAttribute("data-status");
      var statusSet = false;
      if (status && wanted) {
        Array.prototype.forEach.call(status.options, function (choice) {
          if (choice.value === wanted) {
            status.value = wanted;
            statusSet = true;
          }
        });
      }
      if (message) {
        message.textContent = existing
          ? "Template added below your text. Edit it before saving."
          : "Template inserted" + (statusSet ? " and status selected" : "") + ". Edit it before saving.";
      }
      picker.selectedIndex = 0;
      reason.focus();
    });
  });
});
