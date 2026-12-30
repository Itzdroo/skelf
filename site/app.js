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

    /* The order the run is parsed in, not a fade: out of the traced wallet,
       along the first hop, into the exit hop, then fanning out to every wallet
       after it. Each downstream wallet appears as its own line arrives, so the
       picture assembles the way the trace was built. [selector, start ms, dur ms] */
    var SEQ = [
      [".node.root",    0, 380],
      [".edge.e1",    120, 620],
      [".node.exit",  600, 380],
      [".edge.e2",    900, 640],
      [".edge.e3",   1000, 640],
      [".edge.e4",   1100, 640],
      [".edge.e5",   1200, 640],
      [".edge.e6",   1300, 640],
      [".node.d1",   1480, 380],
      [".node.d2",   1580, 380],
      [".node.d3",   1680, 380],
      [".node.d4",   1780, 380],
      [".node.d5",   1880, 380]
    ];

    if (!reduced) {
      SEQ.forEach(function (step) {
        Array.prototype.slice.call(svg.querySelectorAll(step[0])).forEach(function (el) {
          el.style.transitionDelay = step[1] + "ms";
          el.style.transitionDuration = step[2] + "ms";
        });
      });
      if (svg.pauseAnimations) { svg.pauseAnimations(); svg.setCurrentTime(0); }
    }

    function runTrace() {
      if (svg.classList.contains("run")) return;
      if (!reduced) {
        void svg.getBoundingClientRect();          /* flush, so it starts from zero */
        if (svg.setCurrentTime) { svg.setCurrentTime(0); svg.unpauseAnimations(); }
      }
      svg.classList.add("run");
    }

    function stopTrace() {
      if (reduced) return;
      if (svg.pauseAnimations) svg.pauseAnimations();
      svg.classList.remove("run");
    }

    if (reduced || !("IntersectionObserver" in window)) {
      runTrace();
    } else {
      var tio = new IntersectionObserver(function (entries) {
        entries.forEach(function (entry) {
          if (entry.isIntersecting) { runTrace(); } else { stopTrace(); }
        });
      }, { rootMargin: "-4% 0px -8% 0px", threshold: [0, 0.35] });
      tio.observe(svg);
    }
  }

  /* ---------------------------------------------------------------- counter

   * The hero figure counts up to the value the run actually produced, then
   * stops. The number in the HTML is the real one, so with no JS, or with
   * reduced motion, the reader sees the final figure and nothing moves. */

  var counter = document.querySelector("[data-count]");
  if (counter) {
    var target = parseFloat(counter.getAttribute("data-count"));
    var suffix = counter.getAttribute("data-suffix") || "";
    var COUNT_MS = 1600;

    function fmt(v) {
      return v.toLocaleString("en-US", { minimumFractionDigits: 1, maximumFractionDigits: 1 });
    }
    function showFinal() { counter.textContent = fmt(target) + suffix; }

    if (reduced || !("IntersectionObserver" in window) || !window.requestAnimationFrame) {
      showFinal();
    } else {
      var raf = null;
      var counting = false;

      function step(from) {
        return function (now) {
          var p = Math.min(1, (now - from) / COUNT_MS);
          /* ease in and out, like a dial running up, not a number that is
             already most of the way there in the first frame */
          var eased = p < 0.5 ? 2 * p * p : 1 - Math.pow(-2 * p + 2, 2) / 2;
          counter.textContent = fmt(target * eased) + suffix;
          if (p < 1) { raf = requestAnimationFrame(step(from)); }
          else { counting = false; showFinal(); }
        };
      }

      var cio = new IntersectionObserver(function (entries) {
        entries.forEach(function (entry) {
          if (entry.isIntersecting && !counting) {
            counting = true;
            counter.textContent = fmt(0) + suffix;
            raf = requestAnimationFrame(step(performance.now()));
          } else if (!entry.isIntersecting && counting) {
            if (raf) { cancelAnimationFrame(raf); raf = null; }
            counting = false;
            counter.textContent = fmt(0) + suffix;
          }
        });
      }, { threshold: 0.4 });
      cio.observe(counter);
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
