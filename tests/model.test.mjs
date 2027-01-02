import test from "node:test";
import assert from "node:assert/strict";
import { createRequire } from "node:module";

const require = createRequire(import.meta.url);
const Model = require("../Model.js");
const ServiceHost = require("../ServiceHost.js");

const SAMPLE_CARDS = [
  {
    uuid: "CARD-1",
    name: "Deck 1TB",
    mounted: true,
    mountpoint: "/run/media/user/Deck1TB",
    libraryPath: "/run/media/user/Deck1TB",
    steamLinked: true,
    totalBytes: 1024 * 1024 * 1024 * 950,
    freeBytes: 1024 * 1024 * 1024 * 120,
    games: [
      { appId: "1145360", name: "Hades", sizeBytes: 12_000_000_000, isRuntime: false },
      { appId: "1493710", name: "Proton - Experimental", sizeBytes: 1_000_000_000, isRuntime: true },
      { appId: "1091500", name: "Cyberpunk 2077", sizeBytes: 70_000_000_000, isRuntime: false }
    ]
  },
  {
    uuid: "CARD-2",
    name: "Indie 512",
    mounted: false,
    mountpoint: "",
    libraryPath: "",
    steamLinked: false,
    totalBytes: 1024 * 1024 * 1024 * 480,
    freeBytes: 1024 * 1024 * 1024 * 80,
    games: [
      { appId: "367520", name: "Hollow Knight", sizeBytes: 9_000_000_000, isRuntime: false },
      { appId: "504230", name: "Celeste", sizeBytes: 1_200_000_000, isRuntime: false }
    ]
  }
];

test("parseSnapshot handles valid and invalid JSON", () => {
  const ok = Model.parseSnapshot(JSON.stringify({
    timestamp: 123,
    steamInstalled: true,
    cards: SAMPLE_CARDS,
    unmountedCandidates: []
  }));
  assert.equal(ok.ok, true);
  assert.equal(ok.steamInstalled, true);
  assert.equal(ok.cards.length, 2);

  assert.equal(Model.parseSnapshot("").ok, false);
  assert.equal(Model.parseSnapshot("{bad json").ok, false);
});

test("visibleGames hides runtimes, sorts mounted first, and searches both game and card names", () => {
  const all = Model.visibleGames(SAMPLE_CARDS, "", "", true);
  assert.deepEqual(
    all.map((g) => g.name),
    ["Cyberpunk 2077", "Hades", "Celeste", "Hollow Knight"]
  );

  const withRuntimes = Model.visibleGames(SAMPLE_CARDS, "", "", false);
  assert.equal(withRuntimes.length, 5);

  const searchGame = Model.visibleGames(SAMPLE_CARDS, "", "hollow", true);
  assert.equal(searchGame.length, 1);
  assert.equal(searchGame[0].cardName, "Indie 512");
  assert.equal(searchGame[0].cardMounted, false);

  const searchCard = Model.visibleGames(SAMPLE_CARDS, "", "indie", true);
  assert.deepEqual(searchCard.map((g) => g.name), ["Celeste", "Hollow Knight"]);

  const singleCard = Model.visibleGames(SAMPLE_CARDS, "CARD-1", "", true);
  assert.deepEqual(singleCard.map((g) => g.name), ["Cyberpunk 2077", "Hades"]);
});

test("barLabel, barTooltip, heroSubtitle, and formatBytes produce expected output", () => {
  assert.equal(Model.formatBytes(0), "");
  assert.equal(Model.formatBytes(1024 * 1024 * 512), "512 MB");
  assert.equal(Model.formatBytes(1024 * 1024 * 1024 * 12.5), "12.5 GB");

  assert.equal(Model.barLabel(SAMPLE_CARDS, true, true), "2");
  assert.equal(Model.barLabel(SAMPLE_CARDS, true, false), "");

  const tip = Model.barTooltip(SAMPLE_CARDS, [], true, false);
  assert.match(tip, /Deck 1TB/);
  assert.match(tip, /2 games/);
  assert.match(tip, /120\.0 GB free/);

  const errSub = Model.heroSubtitle(SAMPLE_CARDS, [], true, false, "", "Mount failed");
  assert.equal(errSub, "Mount failed");
});

test("detectNewlyMountedCards returns only transitions from offline/absent to mounted", () => {
  const before = [
    { uuid: "CARD-1", name: "Deck 1TB", mounted: true },
    { uuid: "CARD-2", name: "Indie 512", mounted: false }
  ];
  const after = [
    { uuid: "CARD-1", name: "Deck 1TB", mounted: true },
    { uuid: "CARD-2", name: "Indie 512", mounted: true },
    { uuid: "CARD-3", name: "New 256", mounted: true }
  ];
  const newly = Model.detectNewlyMountedCards(before, after);
  assert.deepEqual(newly.map((c) => c.uuid), ["CARD-2", "CARD-3"]);
});

test("ServiceHost looks up thejestersmask.steam-sd-reader via bar.shell.serviceFor", () => {
  const fakeService = { id: "svc" };
  const bar = {
    shell: {
      serviceFor(id) {
        return id === "thejestersmask.steam-sd-reader" ? fakeService : null;
      }
    }
  };
  assert.equal(ServiceHost.hostedService(bar), fakeService);
  assert.equal(ServiceHost.hostedService(null), null);
});

test("sanitizePlainText, barTooltip, and notificationPayload neutralize markup-shaped input", () => {
  const maliciousCard = {
    uuid: "CARD-XSS",
    name: '<img src="https://example.invalid/tracker"> <b>Deck & SD</b>\n\tCard',
    mounted: true,
    steamLinked: true,
    freeBytes: 1024 * 1024 * 1024 * 50,
    games: [{ appId: "1145360", name: "Hades", isRuntime: false }]
  };

  const cleaned = Model.sanitizePlainText(maliciousCard.name);
  assert.equal(cleaned.includes("<"), false);
  assert.equal(cleaned.includes(">"), false);
  assert.equal(cleaned.includes("\n"), false);
  assert.equal(cleaned.includes("\t"), false);

  const tip = Model.barTooltip([maliciousCard], [], true, false);
  assert.equal(tip.includes("<"), false);
  assert.equal(tip.includes(">"), false);
  assert.match(tip, /1 game/);

  const notif = Model.notificationPayload(maliciousCard, true);
  assert.equal(notif.title.includes("<"), false);
  assert.equal(notif.title.includes(">"), false);
  assert.equal(notif.body.includes("<"), false);
  assert.equal(notif.body.includes(">"), false);
  assert.match(notif.body, /1 Steam game ready/);
  assert.match(notif.body, /Linked to Steam/);

  const escapedBody = Model.escapeNotificationMarkup("A & B <b>bold</b>");
  assert.equal(escapedBody.includes("<"), false);
  assert.equal(escapedBody.includes("&amp;"), true);
});

test("barVisible hides the bar icon when no Steam SD cards are inserted", () => {
  const offlineOnly = [{ uuid: "CARD-OFF", name: "Offline 512", mounted: false, games: [] }];
  const unknownUnmounted = [{ device: "/dev/sda1", knownCard: false }];
  const knownUnmounted = [{ device: "/dev/mmcblk0p1", knownCard: true }];

  // Hidden when no Steam SD card is mounted or known-unmounted (even with offline catalog or unknown drive)
  assert.equal(Model.barVisible([], [], false, false), false);
  assert.equal(Model.barVisible(offlineOnly, unknownUnmounted, false, false), false);

  // Visible when a Steam SD card is mounted, a known Steam card is inserted unmounted, panel is open, or in preview
  assert.equal(Model.barVisible(SAMPLE_CARDS, [], false, false), true);
  assert.equal(Model.barVisible(offlineOnly, knownUnmounted, false, false), true);
  assert.equal(Model.barVisible(offlineOnly, [], true, false), true);
  assert.equal(Model.barVisible([], [], false, true), true);
});

test("filterCardGames handles Qt6 QVariantList-like sequence objects (non-Array)", () => {
  const qmlListLikeCard = {
    uuid: "CARD-QML",
    name: "Deck 1TB",
    mounted: true,
    games: {
      0: { appId: "1145360", name: "Hades", isRuntime: false },
      1: { appId: "1493710", name: "Proton", isRuntime: true },
      2: { appId: "1091500", name: "Cyberpunk 2077", isRuntime: false },
      length: 3
    }
  };
  assert.equal(Array.isArray(qmlListLikeCard.games), false);
  assert.equal(Model.filterCardGames(qmlListLikeCard, true).length, 2);
  assert.equal(Model.filterCardGames(qmlListLikeCard, false).length, 3);
});
