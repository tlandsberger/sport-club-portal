// Push-Benachrichtigungen ein- und ausschalten („Meine Anmeldung“) und Hinweis auf der Startseite.
// Elemente mit data-push-notification; ihr Zustand wird über data-push-notification-state gezeigt: off, on, denied, unsupported, error.
// Steht der Zustand nach der (asynchronen) Prüfung fest, bekommt das Element data-push-notification-ready
// (z. B. für Tests und Screenshots, die auf den Endzustand warten).
(function () {
  var roots = document.querySelectorAll("[data-push-notification]");
  if (!roots.length) return;
  var DISMISS_KEY = "portal-push-teaser-dismissed";
  var supported = "serviceWorker" in navigator && "PushManager" in window && "Notification" in window;
  var known = [];
  try {
    var script = document.getElementById("push-notification-endpoints");
    known = script ? JSON.parse(script.textContent) : [];
  } catch (e) { known = []; }

  function setState(root, state) {
    root.querySelectorAll("[data-push-notification-state]").forEach(function (part) {
      part.hidden = part.getAttribute("data-push-notification-state") !== state;
    });
  }
  function markReady(root) {
    root.setAttribute("data-push-notification-ready", "");
  }
  function dismissed() {
    try { return localStorage.getItem(DISMISS_KEY) === "1"; } catch (e) { return false; }
  }
  function keyBytes(base64) {
    var padded = (base64 + "===".slice((base64.length + 3) % 4)).replace(/-/g, "+").replace(/_/g, "/");
    var raw = atob(padded);
    var bytes = new Uint8Array(raw.length);
    for (var i = 0; i < raw.length; i++) bytes[i] = raw.charCodeAt(i);
    return bytes;
  }
  function post(url, csrf, body) {
    return fetch(url, {
      method: "POST",
      credentials: "same-origin",
      headers: { "Content-Type": "application/json", "X-CSRFToken": csrf },
      body: JSON.stringify(body),
    }).then(function (response) {
      if (!response.ok) throw new Error("HTTP " + response.status);
      return response;
    });
  }
  function current() {
    return navigator.serviceWorker.ready.then(function (registration) {
      return registration.pushManager.getSubscription();
    });
  }

  function enable(root) {
    Notification.requestPermission().then(function (permission) {
      if (permission !== "granted") {
        setState(root, "denied");
        return null;
      }
      return navigator.serviceWorker.ready
        .then(function (registration) {
          return registration.pushManager.getSubscription().then(function (existing) {
            return existing || registration.pushManager.subscribe({
              userVisibleOnly: true,
              applicationServerKey: keyBytes(root.getAttribute("data-push-notification-key")),
            });
          });
        })
        .then(function (subscription) {
          return post(root.getAttribute("data-push-notification-url"), root.getAttribute("data-csrf"), subscription.toJSON());
        })
        .then(function () { window.location.reload(); });
    }).catch(function () { setState(root, "error"); });
  }

  function disable(root) {
    current().then(function (subscription) {
      if (!subscription) return null;
      return post(root.getAttribute("data-push-notification-unsubscribe-url"), root.getAttribute("data-csrf"), {
        endpoint: subscription.endpoint,
      }).then(function () { return subscription.unsubscribe(); });
    }).then(function () { window.location.reload(); }).catch(function () { setState(root, "error"); });
  }

  roots.forEach(function (root) {
    var teaser = root.hasAttribute("data-push-notification-teaser");
    root.querySelectorAll("[data-push-notification-enable]").forEach(function (button) {
      button.addEventListener("click", function () { enable(root); });
    });
    root.querySelectorAll("[data-push-notification-disable]").forEach(function (button) {
      button.addEventListener("click", function () { disable(root); });
    });
    root.querySelectorAll("[data-push-notification-dismiss]").forEach(function (button) {
      button.addEventListener("click", function () {
        try { localStorage.setItem(DISMISS_KEY, "1"); } catch (e) {}
        root.hidden = true;
      });
    });

    if (!supported) {
      if (!teaser) setState(root, "unsupported");
      markReady(root);
      return;
    }
    if (teaser && (dismissed() || Notification.permission === "denied")) {
      markReady(root);
      return;
    }
    current().then(function (subscription) {
      // Nur als eingeschaltet zeigen, wenn der Server das Abo auch kennt (z. B. nicht in der Geräteliste entfernt).
      var on = subscription && known.indexOf(subscription.endpoint) !== -1;
      if (teaser) {
        root.hidden = on;
      } else if (on) {
        setState(root, "on");
      } else {
        setState(root, Notification.permission === "denied" ? "denied" : "off");
      }
    }).catch(function () {}).then(function () { markReady(root); });
  });
})();
