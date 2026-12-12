// Cloudflare Turnstile for the forms that email people or notify us (free downloads,
// gap check, incentive calculator, FireSmart report, call requests).
// Renders an "interaction-only" widget in every form that has the hidden honeypot field,
// and adds the token to the form's /api/ request. The server only enforces the check once
// its TURNSTILE_SECRET is set. The site key is public.
(function () {
  var SITEKEY = '0x4AAAAAAGsxZeGzr9HTAEJv';
  var API = /^\/api\/(free-download|firesmart-report|cor-rebate-report|cor-gap-report|call-request)$/;
  var slots = [], lastForm = null, apiPromise = null;

  function loadApi() {
    if (!apiPromise) {
      apiPromise = new Promise(function (resolve) {
        var s = document.createElement('script');
        s.src = 'https://challenges.cloudflare.com/turnstile/v0/api.js?render=explicit';
        s.async = true;
        s.onload = function () { resolve(window.turnstile || null); };
        s.onerror = function () { resolve(null); };
        document.head.appendChild(s);
      });
    }
    return apiPromise;
  }

  function render(slot) {
    if (slot.started) return;
    slot.started = true;
    loadApi().then(function (ts) {
      if (!ts) return;
      slot.id = ts.render(slot.el, {
        sitekey: SITEKEY,
        appearance: 'interaction-only',
        callback: function (t) { slot.token = t; },
        'expired-callback': function () { slot.token = ''; },
        'error-callback': function () { slot.token = ''; }
      });
    });
  }

  function slotFor(form) {
    for (var i = 0; i < slots.length; i++) if (slots[i].form === form) return slots[i];
    return slots.length === 1 ? slots[0] : null;
  }

  function waitForToken(slot, ms) {
    return new Promise(function (resolve) {
      var t0 = Date.now();
      (function poll() {
        if (slot.token || Date.now() - t0 > ms) return resolve(slot.token);
        setTimeout(poll, 150);
      })();
    });
  }

  function init() {
    Array.prototype.forEach.call(document.querySelectorAll('form'), function (form) {
      if (!form.querySelector('[name=website]')) return;
      var el = document.createElement('div');
      el.className = 'ts-slot';
      form.appendChild(el);
      var slot = { form: form, el: el, id: null, token: '', started: false };
      slots.push(slot);
      form.addEventListener('focusin', function () { render(slot); });
      if ('IntersectionObserver' in window) {
        new IntersectionObserver(function (entries, obs) {
          if (entries.some(function (e) { return e.isIntersecting; })) { render(slot); obs.disconnect(); }
        }).observe(form);
      } else { render(slot); }
    });
    if (!slots.length) return;

    document.addEventListener('submit', function (e) {
      lastForm = e.target;
      var s = slotFor(e.target);
      if (s) render(s);
    }, true);

    var realFetch = window.fetch;
    window.fetch = function (input, init) {
      var url = typeof input === 'string' ? input : (input && input.url) || '';
      var slot = API.test(url) && init && typeof init.body === 'string' ? slotFor(lastForm) : null;
      if (!slot) return realFetch.apply(this, arguments);
      var self = this;
      render(slot);
      return waitForToken(slot, 12000).then(function (token) {
        var body;
        try { body = JSON.parse(init.body); } catch (e) { return realFetch.call(self, input, init); }
        if (token) body.turnstileToken = token;
        var next = {};
        for (var k in init) next[k] = init[k];
        next.body = JSON.stringify(body);
        function after() {
          slot.token = '';
          if (window.turnstile && slot.id !== null) { try { window.turnstile.reset(slot.id); } catch (e) {} }
        }
        return realFetch.call(self, input, next).then(function (r) { after(); return r; }, function (err) { after(); throw err; });
      });
    };
  }

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init); else init();
})();
