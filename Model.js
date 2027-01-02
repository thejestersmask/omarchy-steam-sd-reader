function parseSnapshot(raw) {
  var text = String(raw || "").trim()
  if (text === "") return { ok: false, error: "Empty response from Steam SD Reader backend" }
  try {
    var parsed = JSON.parse(text)
    if (!parsed || typeof parsed !== "object") {
      return { ok: false, error: "Invalid JSON from Steam SD Reader backend" }
    }
    return {
      ok: true,
      timestamp: Number(parsed.timestamp || 0),
      steamInstalled: parsed.steamInstalled === true,
      steamVdfPath: String(parsed.steamVdfPath || ""),
      cards: Array.isArray(parsed.cards) ? parsed.cards : [],
      unmountedCandidates: Array.isArray(parsed.unmountedCandidates) ? parsed.unmountedCandidates : []
    }
  } catch (err) {
    return { ok: false, error: "Could not parse Steam SD Reader snapshot" }
  }
}

function parseActionResult(raw, fallbackError) {
  var text = String(raw || "").trim()
  if (text === "") return { ok: false, error: String(fallbackError || "Action failed") }
  try {
    var parsed = JSON.parse(text)
    if (parsed && typeof parsed === "object") {
      return {
        ok: parsed.ok === true,
        error: String(parsed.error || (parsed.ok === true ? "" : (fallbackError || "Action failed"))),
        data: parsed
      }
    }
  } catch (err) {
    // Fall through to plain-text error
  }
  return { ok: false, error: text.length > 160 ? text.slice(0, 157) + "…" : text }
}

// Convert JS arrays and Qt6 QML QVariantList/sequence objects (e.g. Repeater
// modelData nested lists where Array.isArray() is false) into a plain JS Array.
function listOf(value) {
  if (!value || typeof value === "string") return []
  if (Array.isArray(value)) return value
  var length = Number(value.length)
  if (!isFinite(length) || length <= 0) return []
  var out = []
  for (var i = 0; i < length; i++) out.push(value[i])
  return out
}

function filterCardGames(card, hideRuntimeTools) {
  var games = card ? listOf(card.games) : []
  var out = []
  for (var i = 0; i < games.length; i++) {
    var g = games[i]
    if (!g) continue
    if (hideRuntimeTools === true && g.isRuntime === true) continue
    out.push(g)
  }
  return out
}

function mountedCards(cards) {
  var list = listOf(cards)
  var out = []
  for (var i = 0; i < list.length; i++) {
    if (list[i] && list[i].mounted === true) out.push(list[i])
  }
  return out
}

function cardByUuid(cards, uuid) {
  var target = String(uuid || "")
  if (target === "") return null
  var list = listOf(cards)
  for (var i = 0; i < list.length; i++) {
    if (list[i] && String(list[i].uuid || "") === target) return list[i]
  }
  return null
}

function totalGamesCount(cards, hideRuntimeTools) {
  var list = listOf(cards)
  var total = 0
  for (var i = 0; i < list.length; i++) {
    total += filterCardGames(list[i], hideRuntimeTools).length
  }
  return total
}

function mountedGamesCount(cards, hideRuntimeTools) {
  return totalGamesCount(mountedCards(cards), hideRuntimeTools)
}

function visibleGames(cards, selectedCardUuid, searchQuery, hideRuntimeTools) {
  var list = listOf(cards)
  var uuidFilter = String(selectedCardUuid || "")
  var q = String(searchQuery || "").trim().toLowerCase()
  var rows = []

  for (var i = 0; i < list.length; i++) {
    var card = list[i]
    if (!card) continue
    if (uuidFilter !== "" && String(card.uuid || "") !== uuidFilter) continue

    var cardName = String(card.name || "SD Card")
    var cardMatches = q !== "" && cardName.toLowerCase().indexOf(q) !== -1
    var games = filterCardGames(card, hideRuntimeTools)

    for (var j = 0; j < games.length; j++) {
      var game = games[j]
      var gameName = String(game.name || "")
      if (q !== "" && !cardMatches && gameName.toLowerCase().indexOf(q) === -1) continue
      rows.push({
        appId: String(game.appId || ""),
        name: gameName,
        sizeBytes: Number(game.sizeBytes || 0),
        installDir: String(game.installDir || ""),
        source: String(game.source || "acf"),
        isRuntime: game.isRuntime === true,
        cardUuid: String(card.uuid || ""),
        cardName: cardName,
        cardMounted: card.mounted === true,
        cardMountpoint: String(card.mountpoint || ""),
        cardLibraryPath: String(card.libraryPath || ""),
        cardSteamLinked: card.steamLinked === true
      })
    }
  }

  rows.sort(function(a, b) {
    if (a.cardMounted !== b.cardMounted) return a.cardMounted ? -1 : 1
    var nameCmp = a.name.toLowerCase().localeCompare(b.name.toLowerCase())
    if (nameCmp !== 0) return nameCmp
    return a.cardName.toLowerCase().localeCompare(b.cardName.toLowerCase())
  })
  return rows
}

function formatBytes(bytes) {
  var value = Number(bytes || 0)
  if (!isFinite(value) || value <= 0) return ""
  var units = ["B", "KB", "MB", "GB", "TB"]
  var idx = 0
  while (value >= 1024 && idx < units.length - 1) {
    value /= 1024
    idx += 1
  }
  return (idx >= 3 ? value.toFixed(1) : Math.round(value)) + " " + units[idx]
}

function plural(count, singular, pluralWord) {
  return count === 1 ? ("1 " + singular) : (count + " " + (pluralWord || (singular + "s")))
}

function sanitizePlainText(value, maxLength) {
  var limit = typeof maxLength === "number" && maxLength > 0 ? maxLength : 160
  var cleaned = String(value === undefined || value === null ? "" : value)
    .replace(/[\x00-\x1f\x7f]+/g, " ")
    .replace(/</g, "\u2039")
    .replace(/>/g, "\u203a")
    .replace(/\s+/g, " ")
    .trim()
  if (cleaned.length > limit) {
    return cleaned.slice(0, Math.max(1, limit - 1)).trim() + "\u2026"
  }
  return cleaned
}

function escapeNotificationMarkup(value, maxLength) {
  return sanitizePlainText(value, maxLength).replace(/&/g, "&amp;")
}

function notificationPayload(card, hideRuntimeTools) {
  if (!card) return null
  var games = filterCardGames(card, hideRuntimeTools)
  var cardName = sanitizePlainText(card.name || "SD Card", 80) || "SD Card"
  var title = "Steam SD card detected: " + cardName
  var parts = [plural(games.length, "Steam game") + " ready"]
  var freeText = formatBytes(card.freeBytes)
  if (freeText !== "") parts.push(freeText + " free")
  if (card.steamLinked === true) parts.push("Linked to Steam")
  return {
    title: title,
    body: escapeNotificationMarkup(parts.join(" · "), 240)
  }
}

function knownUnmountedCards(unmountedCandidates) {
  var list = listOf(unmountedCandidates)
  var out = []
  for (var i = 0; i < list.length; i++) {
    if (list[i] && list[i].knownCard === true) out.push(list[i])
  }
  return out
}

function hasInsertedSteamCard(cards, unmountedCandidates) {
  return mountedCards(cards).length > 0 || knownUnmountedCards(unmountedCandidates).length > 0
}

function barVisible(cards, unmountedCandidates, opened, previewMode) {
  if (previewMode === true || opened === true) return true
  return hasInsertedSteamCard(cards, unmountedCandidates)
}

function barLabel(cards, hideRuntimeTools, showBarCount) {
  if (!showBarCount) return ""
  var active = mountedCards(cards)
  if (active.length === 0) return ""
  var count = mountedGamesCount(cards, hideRuntimeTools)
  return count > 0 ? String(count) : ""
}

function barTooltip(cards, unmountedCandidates, hideRuntimeTools, scanning) {
  if (scanning) return "Scanning Steam SD cards…"
  var active = mountedCards(cards)
  var unmounted = listOf(unmountedCandidates)

  if (active.length === 1) {
    var c = active[0]
    var count = filterCardGames(c, hideRuntimeTools).length
    var free = formatBytes(c.freeBytes)
    var detail = sanitizePlainText(c.name || "SD Card", 80) + " · " + plural(count, "game")
    if (free !== "") detail += " · " + free + " free"
    return detail
  }
  if (active.length > 1) {
    var mountedGames = mountedGamesCount(cards, hideRuntimeTools)
    return plural(active.length, "SD card") + " mounted · " + plural(mountedGames, "game")
  }
  if (unmounted.length > 0) {
    return plural(unmounted.length, "unmounted card") + " detected · click to mount"
  }
  var allCards = listOf(cards)
  if (allCards.length > 0) {
    return "No SD card inserted · " + plural(allCards.length, "card") + " (" + plural(totalGamesCount(allCards, hideRuntimeTools), "game") + ") cataloged"
  }
  return "Steam SD Reader · Insert an SD card with Steam games"
}

function heroSubtitle(cards, unmountedCandidates, hideRuntimeTools, scanning, actionStatus, lastError) {
  if (String(actionStatus || "") !== "") return sanitizePlainText(actionStatus, 160)
  if (String(lastError || "") !== "") return sanitizePlainText(lastError, 160)
  if (scanning) return "Scanning removable drives…"

  var active = mountedCards(cards)
  var unmounted = listOf(unmountedCandidates)
  if (active.length === 1) {
    var c = active[0]
    var count = filterCardGames(c, hideRuntimeTools).length
    var free = formatBytes(c.freeBytes)
    var text = sanitizePlainText(c.name || "SD Card", 80) + " · " + plural(count, "game")
    if (free !== "") text += " · " + free + " free"
    return text
  }
  if (active.length > 1) {
    return plural(active.length, "card") + " mounted · " + plural(mountedGamesCount(cards, hideRuntimeTools), "game")
  }
  if (unmounted.length > 0) {
    return plural(unmounted.length, "unmounted drive") + " ready to mount"
  }
  var allCards = listOf(cards)
  if (allCards.length > 0) {
    return plural(allCards.length, "card") + " cataloged · " + plural(totalGamesCount(allCards, hideRuntimeTools), "game")
  }
  return "No Steam SD cards cataloged yet"
}

function detectNewlyMountedCards(prevCards, nextCards) {
  var prevMounted = {}
  var prev = listOf(prevCards)
  for (var i = 0; i < prev.length; i++) {
    if (prev[i] && prev[i].mounted === true && prev[i].uuid) {
      prevMounted[String(prev[i].uuid)] = true
    }
  }
  var newly = []
  var next = listOf(nextCards)
  for (var j = 0; j < next.length; j++) {
    var c = next[j]
    if (c && c.mounted === true && c.uuid && !prevMounted[String(c.uuid)]) {
      newly.push(c)
    }
  }
  return newly
}

if (typeof module !== "undefined") {
  module.exports = {
    parseSnapshot: parseSnapshot,
    parseActionResult: parseActionResult,
    filterCardGames: filterCardGames,
    mountedCards: mountedCards,
    cardByUuid: cardByUuid,
    totalGamesCount: totalGamesCount,
    mountedGamesCount: mountedGamesCount,
    visibleGames: visibleGames,
    formatBytes: formatBytes,
    plural: plural,
    sanitizePlainText: sanitizePlainText,
    escapeNotificationMarkup: escapeNotificationMarkup,
    notificationPayload: notificationPayload,
    knownUnmountedCards: knownUnmountedCards,
    hasInsertedSteamCard: hasInsertedSteamCard,
    barVisible: barVisible,
    barLabel: barLabel,
    barTooltip: barTooltip,
    heroSubtitle: heroSubtitle,
    detectNewlyMountedCards: detectNewlyMountedCards
  }
}
