/* Skelf marketing site - progressive enhancement.
 *
 * Three jobs, none of which the page depends on:
 *   1. reveal sections once, as they come into view
 *   2. run the trace drawing the first time the graph is seen
 *   3. post the two forms
 *
 * No scroll listeners, no framework, no layout reads on scroll.
 */
(function () {
  "use strict";
  var root = document.documentElement;
  var reduced = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;

  window.__skelfReady = true;

  /* ---------------------------------------------------------------- reveal */

  var reveals = Array.prototype.slice.call(document.querySelectorAll("[data-reveal]"));

  function showAll() {
    reveals.forEach(function (el) { el.classList.add("is-in"); });
  }

  if (reduced || !("IntersectionObserver" in window)) {
    root.classList.add("no-anim");
    showAll();
  } else {
    /* Replays in both directions: an element that leaves the viewport goes back
       to its starting state, so it animates again on re-entry whether the page
       is being scrolled down or up. Two thresholds give it hysteresis, so an
       element sitting on the boundary cannot flicker in and out. */
    var io = new IntersectionObserver(function (entries) {
      entries.forEach(function (entry) {
        if (entry.isIntersecting && entry.intersectionRatio > 0) {
          entry.target.classList.add("is-in");
        } else if (!entry.isIntersecting) {
          entry.target.classList.remove("is-in");
        }
      });
    }, { rootMargin: "-4% 0px -8% 0px", threshold: [0, 0.01] });

    /* Whatever is on screen at load is simply shown: no entrance for the first
       sentence, and no flash of it sliding in while the reader is already
       looking at it. The class is dropped on the next frame so the transitions
       are live again for the first scroll. */
    root.classList.add("booting");
    reveals.forEach(function (el) {
      if (el.getBoundingClientRect().top < window.innerHeight * 0.9) {
        el.classList.add("is-in");
      }
    });
    requestAnimationFrame(function () {
      requestAnimationFrame(function () { root.classList.remove("booting"); });
    });

    reveals.forEach(function (el) { io.observe(el); });
  }

  /* ----------------------------------------------------------------- trace */

  var svg = document.getElementById("trace-svg");
  if (svg) {
    var edges = Array.prototype.slice.call(svg.querySelectorAll(".edge"));
    edges.forEach(function (path) {
      if (path.getTotalLength) {
        path.style.setProperty("--len", Math.ceil(path.getTotalLength()));
      }
    });

    if (!reduced && svg.pauseAnimations) {
      svg.pauseAnimations();
      svg.setCurrentTime(0);
    }

    function runTrace() {
      if (reduced) { svg.classList.add("run"); return; }
      svg.classList.add("run");
      if (svg.setCurrentTime) {
        svg.setCurrentTime(0);
        svg.unpauseAnimations();
      }
    }

    if (reduced || !("IntersectionObserver" in window)) {
      runTrace();
    } else {
      var tio = new IntersectionObserver(function (entries) {
        entries.forEach(function (entry) {
          if (entry.isIntersecting) { runTrace(); tio.disconnect(); }
        });
      }, { threshold: 0.35 });
      tio.observe(svg);
    }
  }

  /* ---------------------------------------------------------------- payment

   * ONE PLACE TO CHANGE THE UPI ID. Every "Pay by UPI" panel on the pricing
   * page reads this constant.
   *
   * It is deliberately not a handle-like string: "upi placeholder here" cannot
   * route money anywhere, so the page is safe with it in place. Dhruv swaps in
   * the real ID when someone actually wants to pay, and the copy button appears
   * by itself once the value contains an @. */
  var UPI_ID = "upi placeholder here";
  var UPI_LOOKS_REAL = UPI_ID.indexOf("@") > 0;

  Array.prototype.slice.call(document.querySelectorAll(".upi")).forEach(function (box) {
    var idEl = box.querySelector(".upi-id");
    if (!idEl) return;
    idEl.textContent = UPI_ID;
    if (!UPI_LOOKS_REAL) return;
    var copy = document.createElement("button");
    copy.type = "button";
    copy.className = "upi-copy";
    copy.textContent = "Copy";
    copy.addEventListener("click", function () {
      if (navigator.clipboard) {
        navigator.clipboard.writeText(UPI_ID).then(function () {
          copy.textContent = "Copied";
          setTimeout(function () { copy.textContent = "Copy"; }, 1600);
        });
      }
    });
    idEl.parentNode.appendChild(copy);
  });

  /* ----------------------------------------------------------------- forms */

  function post(url, body, timeoutMs) {
    var controller = window.AbortController ? new AbortController() : null;
    var timer = setTimeout(function () { if (controller) controller.abort(); }, timeoutMs || 45000);
    return fetch(url, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
      signal: controller ? controller.signal : undefined
    }).then(function (response) {
      clearTimeout(timer);
      return response.json().catch(function () { return {}; }).then(function (data) {
        return { ok: response.ok, status: response.status, data: data };
      });
    }, function (error) {
      clearTimeout(timer);
      throw error;
    });
  }

  function messageFrom(result) {
    var detail = result.data && result.data.detail;
    if (detail && detail.message) return detail.message;
    if (typeof detail === "string") return detail;
    if (result.status === 429) return "Too many messages just now. Try again in a few minutes.";
    if (result.status === 422) return "Check the email address and try again.";
    return "That did not go through. Email dhruv.rajagopalan1306@gmail.com and it will reach the same place.";
  }

  function wire(formId, statusId, url, payload, working, done) {
    var form = document.getElementById(formId);
    var status = document.getElementById(statusId);
    if (!form || !status) return;
    var button = form.querySelector("button[type=submit]");
    var label = button ? button.textContent : "";

    form.addEventListener("submit", function (event) {
      event.preventDefault();
      status.className = "form-status";
      var body = payload(form);
      if (!body) return;
      if (button) { button.disabled = true; button.textContent = working; }
      status.textContent = "Sending…";
      var wake = setTimeout(function () {
        status.textContent = "Waking the server, this can take up to a minute…";
      }, 4000);

      post(url, body).then(function (result) {
        clearTimeout(wake);
        if (result.ok) {
          status.className = "form-status ok";
          status.textContent = done;
          form.reset();
        } else {
          status.textContent = messageFrom(result);
        }
      }).catch(function () {
        clearTimeout(wake);
        status.textContent = "That did not go through. Email dhruv.rajagopalan1306@gmail.com and it will reach the same place.";
      }).then(function () {
        if (button) { button.disabled = false; button.textContent = label; }
      });
    });
  }

  wire("signup-form", "signup-status", "/api/signup", function (form) {
    var email = form.email.value.trim();
    var consent = document.getElementById("signup-consent");
    if (!email || email.indexOf("@") < 1) {
      document.getElementById("signup-status").textContent = "Enter an email address.";
      return null;
    }
    return { email: email, consent: !consent || consent.checked };
  }, "Saving…", "Saved. You will hear from us when there is something to read.");

  wire("enquiry-form", "enquiry-status", "/api/enquiry", function (form) {
    var status = document.getElementById("enquiry-status");
    var name = form.name.value.trim();
    var email = form.email.value.trim();
    var message = form.message.value.trim();
    var company = form.company ? form.company.value : "";
    if (!name || !email || !message) {
      status.textContent = "A name, an email and a line about the case, please.";
      return null;
    }
    if (message.length > 1200) {
      status.textContent = "Keep it under 1,200 characters.";
      return null;
    }
    return { name: name, email: email, message: message, company: company };
  }, "Sending…", "Sent. Dhruv reads these himself, usually the same day.");
})();
