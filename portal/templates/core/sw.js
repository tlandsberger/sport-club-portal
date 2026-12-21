{% load static %}// Schlanker Service Worker: macht das Portal installierbar, zeigt ohne Netz eine Offline-Seite und
// empfängt Push-Benachrichtigungen.
// Inhalte werden bewusst nicht zwischengespeichert (personenbezogene Daten, immer aktueller Stand).
const CACHE = "portal-offline-{{ portal_version|escapejs }}";
const OFFLINE_URL = "{% url 'offline' %}";
const ACTION_URL = "{% url 'push_notification_action' %}";
const TITLE = "{{ club.name|escapejs }}";
// Icons der Push-Benachrichtigungen aus dem App-Icon des Vereins (Erscheinungsbild). Android zeigt das „icon“ rechts
// groß und rund zugeschnitten, darum dort das vollflächige (maskierbare) Motiv. Ein „badge“ fehlt bewusst: Android
// braucht dafür eine einfarbige Form, die das App-Icon nicht liefert.
const ICONS = {{ notification_icons_json|safe }};
const IMAGES = ICONS.icon ? { icon: /Android/i.test(self.navigator.userAgent) ? ICONS.round : ICONS.icon } : {};

self.addEventListener("install", (event) => {
  event.waitUntil(caches.open(CACHE).then((cache) => cache.addAll([
    OFFLINE_URL,
    "{% static 'vendor/app.css' %}",
    "{% static 'vendor/bootstrap-icons/bootstrap-icons.min.css' %}",
    "{% static 'js/theme-init.js' %}"
  ])));
  self.skipWaiting();
});

self.addEventListener("activate", (event) => {
  event.waitUntil(caches.keys().then((keys) =>
    Promise.all(keys.filter((key) => key !== CACHE).map((key) => caches.delete(key)))
  ).then(() => self.clients.claim()));
});

self.addEventListener("fetch", (event) => {
  if (event.request.mode === "navigate") {
    event.respondWith(fetch(event.request).catch(() => caches.match(OFFLINE_URL)));
  }
});

// Push-Benachrichtigung: Titel, Text, Ziel-URL und optionale Knöpfe (actions) mit signiertem Token kommen vom Server.
self.addEventListener("push", (event) => {
  let data = {};
  try {
    data = event.data ? event.data.json() : {};
  } catch (error) {
    data = { body: event.data ? event.data.text() : "" };
  }
  const actions = data.actions || [];
  event.waitUntil(self.registration.showNotification(data.title || TITLE, {
    body: data.body || "",
    ...IMAGES,
    tag: data.tag,
    data: { url: data.url || "/", actions },
    actions: actions.map((action) => ({ action: action.action, title: action.title })),
  }));
});

function openPage(url) {
  const target = new URL(url || "/", self.location.origin);
  return self.clients.matchAll({ type: "window", includeUncontrolled: true }).then((windows) => {
    for (const client of windows) {
      if (new URL(client.url).pathname === target.pathname && "focus" in client) return client.focus();
    }
    return self.clients.openWindow(target.href);
  });
}

self.addEventListener("notificationclick", (event) => {
  const notification = event.notification;
  const data = notification.data || {};
  notification.close();
  const action = (data.actions || []).find((item) => item.action === event.action);
  if (!action || action.url) {
    event.waitUntil(openPage(action ? action.url : data.url));
    return;
  }
  // Knopf: Aktion direkt ausführen und das Ergebnis als kurze Nachricht zeigen; klappt es nicht, Seite öffnen.
  event.waitUntil(
    fetch(ACTION_URL, { method: "POST", body: new URLSearchParams({ token: action.token }) })
      .then((response) => response.json())
      .then((result) => {
        const shown = self.registration.showNotification(TITLE, {
          body: result.message,
          ...IMAGES,
          tag: (notification.tag || "aktion") + "-ergebnis",
        });
        return result.ok ? shown : shown.then(() => openPage(result.url || data.url));
      })
      .catch(() => openPage(data.url)),
  );
});
