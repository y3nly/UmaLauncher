"""JavaScript and CSS snippets injected into GameTora and auxiliary browser windows."""

FRAME_HEALTH_CHECK_JS = """
const expected = new URL(arguments[0]);
const navigationEntry = performance.getEntriesByType("navigation")[0];
let requested = null;
try {
    requested = new URL(navigationEntry?.name || "");
} catch (_error) {}
const allAtOnce = document.getElementById("allAtOnceCheckbox");
const expandEvents = document.getElementById("expandEventsCheckbox");
const viewer = document.getElementById("viewer-box-main");
const eventButtons = viewer?.querySelectorAll(
    "button[aria-expanded], button[class^='sc-']"
).length || 0;
return Boolean(requested)
    && requested.origin === expected.origin
    && requested.pathname.replace(/\\/$/, '') === expected.pathname.replace(/\\/$/, '')
    && requested.search === expected.search
    && location.origin === expected.origin
    && location.pathname.replace(/\\/$/, '') === expected.pathname.replace(/\\/$/, '')
    && (document.readyState === 'interactive' || document.readyState === 'complete')
    && Boolean(document.getElementById('__next'))
    && Boolean(allAtOnce?.checked)
    && !Boolean(expandEvents?.checked)
    && eventButtons > 0;
"""

FRAME_DOCUMENT_READY_JS = """
const expected = new URL(arguments[0]);
const navigationEntry = performance.getEntriesByType("navigation")[0];
let requested = null;
try {
    requested = new URL(navigationEntry?.name || "");
} catch (_error) {}
return Boolean(requested)
    && requested.origin === expected.origin
    && requested.pathname.replace(/\\/$/, '') === expected.pathname.replace(/\\/$/, '')
    && requested.search === expected.search
    && location.origin === expected.origin
    && location.pathname.replace(/\\/$/, '') === expected.pathname.replace(/\\/$/, '')
    && (document.readyState === 'interactive' || document.readyState === 'complete')
    && Boolean(document.getElementById('__next'));
"""

FRAME_CONFIGURE_VIEWER_JS = """
const allAtOnce = document.getElementById("allAtOnceCheckbox");
const expandEvents = document.getElementById("expandEventsCheckbox");
if (!allAtOnce || !expandEvents) return false;
if (!allAtOnce.checked) allAtOnce.click();
if (expandEvents.checked) expandEvents.click();
const viewer = document.getElementById("viewer-box-main");
// GameTora now hides common and race events per source.
// Enable source filters, never the choices inside event cards.
const hiddenSources = [...(viewer?.querySelectorAll(
    "div[id^='event-viewer-'] input[type='checkbox']"
) || [])].filter(input => !input.closest("section") && !input.checked);
hiddenSources.forEach(input => input.click());
if (hiddenSources.length) return false;
const eventButtons = viewer?.querySelectorAll(
    "button[aria-expanded], button[class^='sc-']"
).length || 0;
return allAtOnce.checked
    && !expandEvents.checked
    && eventButtons > 0;
"""

SELECT_RANDOM_SUPPORT_MODERN_JS = """
const supportId = String(arguments[0]);
const quickLookup = document.getElementById("viewer-box-quick");
const extraSupport = document.getElementById("boxSupportExtra");
if (!quickLookup || !extraSupport) return "waiting-page";

const expectedImage = "support_card_s_" + supportId + ".png";
if ([...quickLookup.querySelectorAll("img")].some(image =>
    String(image.getAttribute("src") || "").includes(expectedImage)
)) return "ready";

const supportDialog = [...document.querySelectorAll(
    '[role="dialog"][data-gt-modal-root="true"]'
)].find(dialog => {
    const style = window.getComputedStyle(dialog);
    return dialog.querySelector('button[data-modal-tab="all"]')
        && dialog.getClientRects().length > 0
        && style.display !== "none"
        && style.visibility !== "hidden";
});
if (!supportDialog) {
    extraSupport.click();
    return "opening";
}

const allTab = supportDialog.querySelector(
    'button[data-modal-tab="all"]'
);
if (allTab?.getAttribute("aria-selected") !== "true") {
    allTab.click();
    return "changing-filters";
}

const activeType = [...supportDialog.querySelectorAll(
    'input[id="speed"], input[id="stamina"], '
    + 'input[id="power"], input[id="guts"], '
    + 'input[id="intelligence"], input[id="friend"], '
    + 'input[id="group"]'
)].map(input => supportDialog.querySelector(
    'label[for="' + input.id + '"]'
)).find(label => label?.className.includes("_active"));
if (activeType) {
    activeType.click();
    return "changing-filters";
}

const upcoming = supportDialog.querySelector(
    '#showUpcomingCBSPO, [id*="showUpcoming"]'
);
if (upcoming && !upcoming.checked) {
    upcoming.click();
    return "changing-filters";
}

const uncheckedRarity = [...supportDialog.querySelectorAll(
    'input[id^="spo_rarity_"]'
)].find(input => !input.checked);
if (uncheckedRarity) {
    uncheckedRarity.click();
    return "changing-filters";
}

const card = document.getElementById(supportId);
if (card && supportDialog.contains(card)) {
    card.click();
    return "selected";
}
return "waiting-card";
"""

CLOSE_SUPPORT_DIALOG_JS = """
const supportDialog = [...document.querySelectorAll(
    '[role="dialog"][data-gt-modal-root="true"]'
)].find(dialog =>
    dialog.querySelector('button[data-modal-tab="all"]')
    && dialog.getClientRects().length > 0
);
supportDialog?.querySelector('img[src="/images/ui/close.png"]')
    ?.closest("button, div")?.click();
"""

SELECT_RANDOM_SUPPORT_LEGACY_JS = """
document.getElementById("boxSupportExtra")?.click();
var cont = document.querySelector('button[data-modal-tab="all"]')?.parentElement?.parentElement?.parentElement;
if (!cont) cont = document.querySelector('[class^="filters_hide"]')?.parentElement?.parentElement?.parentElement;
if (!cont) cont = document.querySelector('div[class*="filters_checkbox"]')?.parentElement?.parentElement?.parentElement?.parentElement;
if (cont) {
    cont.querySelector('button[data-modal-tab="all"]')?.click();
    var rarity = cont.querySelector('[id*="ShowR"]');
    var upcoming = cont.querySelector('[id*="showUpcoming"]');
    var onlyOwned = cont.querySelector('[id*="onlyOwned"]');
    var supportFilters = cont.querySelector('[id*="spo_rarity_3"]')?.parentElement?.parentElement;
    var generalFilters = supportFilters?.previousSibling
        || document.querySelector('[class^="filters_hide"]')?.parentElement?.parentElement;
    [supportFilters, generalFilters].forEach(group => {
        if (!group) return;
        for (let child of group.children) {
            let filter = child?.querySelector('label');
            if (filter?.className.includes("_active")) filter.click();
        }
    });
    if (rarity && !rarity.checked) rarity.click();
    if (upcoming && !upcoming.checked) upcoming.click();
    if (onlyOwned && onlyOwned.checked) onlyOwned.click();
}
var card = document.getElementById(String(arguments[0]));
if (card) card.click();
else cont?.parentElement?.parentElement?.querySelector('img[src="/images/ui/close.png"]')?.click();
"""

FIND_EVENT_ELEMENTS_JS = """
const buttons = document.querySelectorAll(
    "div[id^='event-viewer-'] button[aria-expanded], " +
    "div[id^='event-viewer-'] button[class^='sc-'], " +
    "div[class^='compatibility_result_box_'] button[aria-expanded], " +
    "div[class^='compatibility_result_box_'] button[class^='sc-'], " +
    "#viewer-box-main button[aria-expanded]"
);
let matches = [];
for (let item of buttons) {
    if (item.textContent.includes(arguments[0])) {
        matches.push([
            item.textContent.length - arguments[0].length,
            item,
            item.textContent
        ]);
    }
}
return matches;
"""

EVENT_CHOICES_VISIBLE_JS = """
const anchor = arguments[0];
if (!anchor) {
    return false;
}

const isOpenOutcome = element => {
    if (!element?.isConnected) return false;
    const style = window.getComputedStyle(element);
    const box = element.matches?.(".tippy-box")
        ? element
        : element.querySelector?.(":scope > .tippy-box");
    return style.display !== "none"
        && box?.getAttribute("data-state") === "visible";
};
const normalize = value => String(value || "")
    .replace(/\\s+/g, " ").trim().toLowerCase();
const eventTitle = normalize(anchor.textContent);
const linkedIds = [
    anchor.getAttribute("aria-controls"),
    anchor.getAttribute("aria-describedby")
].filter(Boolean);
const candidates = [
    anchor._tippy?.popper,
    ...linkedIds.map(id => document.getElementById(id)),
    ...document.querySelectorAll("div[data-tippy-root]")
].filter((element, index, all) =>
    element && all.indexOf(element) === index && isOpenOutcome(element)
);
return candidates.some(root =>
    normalize(root.textContent).includes(eventTitle)
);
"""

NAVIGATE_EVENT_CHAIN_JS = """
const state = document.getElementById("ul-event-focus-state");
return state?.navigate?.(arguments[0]) || null;
"""

POLL_EVENT_CHAIN_JS = """
const state = document.getElementById("ul-event-focus-state");
state?.install?.();
return {
    chain: state?.chainInfo?.() || null,
    event: state?.extract?.() || null
};
"""

EXTRACT_FOCUSED_EVENT_JS = """
const state = document.getElementById("ul-event-focus-state");
state?.install?.();
return state?.extract?.() || null;
"""

CLEAR_FOCUSED_EVENT_JS = """
document.getElementById("ul-event-focus-state")?.clear?.();
"""

FOCUS_EVENT_MODERN_JS = """
const anchor = arguments[0];
const ownedStatuses = arguments[1] || [];
let state = document.getElementById("ul-event-focus-state");
if (!state) {
    state = document.createElement("div");
    state.id = "ul-event-focus-state";
    state.hidden = true;
    document.body.appendChild(state);
}
state.clear?.();
state.anchor = anchor;
state.packetAnchor = anchor;
const active = anchor.closest(
    "div[id^='event-viewer-'], div[class^='compatibility_result_box_']"
);
state.activeContainer = active;
const previousScroll = {x: window.scrollX, y: window.scrollY};
const changed = [];
document.querySelectorAll(
    "div[id^='event-viewer-'], div[class^='compatibility_result_box_']"
).forEach(container => {
    if (container !== active && !container.contains(anchor)) {
        changed.push([container, container.style.display]);
        container.style.display = "none";
    }
});
const isOpenOutcome = element => {
    if (!element?.isConnected) return false;
    const style = getComputedStyle(element);
    const box = element.matches?.(".tippy-box")
        ? element
        : element.querySelector?.(":scope > .tippy-box");
    return style.display !== "none"
        && box?.getAttribute("data-state") === "visible";
};
const normalize = value => String(value || "")
    .replace(/\\s+/g, " ").trim().toLowerCase();
const chainMarker = /^\\(\\s*[\\u276f>]+\\s*\\)\\s*/;
const siblingButtons = Array.from(
    anchor.parentElement?.querySelectorAll(":scope > button") || []
);
const markedChain = siblingButtons.filter(button =>
    chainMarker.test(String(button.textContent || "").trim())
);
const markedIndex = markedChain.indexOf(anchor);
state.chainAnchors = markedIndex >= 0 ? markedChain : [anchor];
state.chainIndex = markedIndex >= 0 ? markedIndex : 0;
state.packetChainIndex = state.chainIndex;
state.chainInfo = () => ({
    title: String(state.anchor?.textContent || "Event")
        .replace(/\\s+/g, " ").trim(),
    index: state.chainIndex,
    total: state.chainAnchors.length,
    packetIndex: state.packetChainIndex
});
state.clearFocus = () => {
    state.activeOutcome?.classList.remove("ul-active-event-outcome");
    state.focusStyle?.remove();
    const outcome = state.activeOutcome;
    const parent = state.outcomeParent;
    const next = state.outcomeNext;
    if (outcome?.isConnected && parent?.isConnected) {
        if (next && next.parentNode === parent) {
            parent.insertBefore(outcome, next);
        } else {
            parent.appendChild(outcome);
        }
    }
    delete state.activeOutcome;
    delete state.outcomeParent;
    delete state.outcomeNext;
    delete state.focusStyle;
};
state.install = () => {
    const currentAnchor = state.anchor;
    if (!currentAnchor) return null;
    const eventTitle = normalize(currentAnchor.textContent);
    const roots = Array.from(
        document.querySelectorAll("div[data-tippy-root]")
    ).filter(isOpenOutcome);
    const linkedOutcome = currentAnchor._tippy?.popper;
    const outcome = (isOpenOutcome(linkedOutcome) ? linkedOutcome : null)
    || roots.find(root =>
        normalize(root.textContent).startsWith(eventTitle)
    ) || roots.find(root =>
        normalize(root.textContent).includes(eventTitle)
    );
    if (!outcome) return null;
    if (
        state.activeOutcome === outcome
        && state.focusStyle?.isConnected
    ) {
        return outcome;
    }

    state.clearFocus?.();
    state.activeOutcome = outcome;
    state.outcomeParent = outcome.parentNode;
    state.outcomeNext = outcome.nextSibling;
    outcome.classList.add("ul-active-event-outcome");
    if (outcome.parentNode !== document.body) {
        document.body.appendChild(outcome);
    }

    const focusStyle = document.createElement("style");
    focusStyle.id = "ul-event-focus-style";
    focusStyle.textContent = `
        html, body {
            width: 100% !important;
            height: auto !important;
            min-height: 0 !important;
            margin: 0 !important;
            padding: 0 !important;
            overflow: hidden !important;
            background: var(--c-bg-main, #11141b) !important;
        }
        body > :not(.ul-active-event-outcome):not(script):not(style) {
            display: none !important;
        }
        .ul-active-event-outcome {
            position: static !important;
            inset: auto !important;
            transform: none !important;
            width: 100% !important;
            max-width: none !important;
            margin: 0 !important;
            padding: 0 !important;
            visibility: visible !important;
        }
        .ul-active-event-outcome > .tippy-box {
            width: 100% !important;
            max-width: none !important;
            margin: 0 !important;
            border-radius: 0 !important;
            background: #11141b !important;
            color: #f3f5f8 !important;
            box-shadow: none !important;
        }
        .ul-active-event-outcome .tippy-content {
            padding: 0 !important;
            font-family: Inter, "Segoe UI", system-ui, sans-serif !important;
            font-size: 13px !important;
        }
        .ul-active-event-outcome .tippy-content > div > div > div:first-child {
            display: none !important;
        }
        .ul-active-event-outcome .tippy-content > div > div > div:last-child {
            display: grid !important;
            gap: 6px !important;
            padding: 8px !important;
            background: #11141b !important;
        }
        .ul-active-event-outcome .tippy-content > div > div > div:last-child > div {
            margin: 0 !important;
            padding: 8px 10px !important;
            border: 1px solid rgba(255, 255, 255, 0.11) !important;
            border-radius: 6px !important;
            background: #202430 !important;
            line-height: 1.35 !important;
        }
        .ul-active-event-outcome .tippy-content > div > div > div:last-child > div
            > div:first-child:not(:last-child) {
            margin: 0 0 4px !important;
            color: #aeb5c2 !important;
            font-size: 11px !important;
            font-weight: 700 !important;
            letter-spacing: 0.04em !important;
            text-transform: uppercase !important;
        }
        .ul-active-event-outcome .tippy-content > div > div > div:last-child > div
            > div:last-child {
            line-height: 1.4 !important;
        }
        .ul-active-event-outcome .tippy-arrow {
            display: none !important;
        }
        .ul-active-event-outcome * {
            max-height: none !important;
            overflow-y: visible !important;
        }
    `;
    document.head.appendChild(focusStyle);
    state.focusStyle = focusStyle;
    window.scrollTo(0, 0);
    return outcome;
};
state.extract = () => {
    const outcome = state.activeOutcome || state.install?.();
    if (!outcome) return null;
    const content = outcome.querySelector(".tippy-content");
    // Current GameTora cards use a semantic section and h3,
    // with condition/filter blocks before the reward wrapper.
    // Keep the old div layout for cached/older pages.
    const section = content?.querySelector("section:has(h3)");
    const card = section || content?.firstElementChild?.firstElementChild;
    const heading = section?.querySelector("h3");
    const header = heading?.parentElement || card?.firstElementChild;
    const body = header?.nextElementSibling;
    const outcomeList = section
        ? body?.lastElementChild?.firstElementChild
        : body;
    if (!card || !outcomeList) return null;

    const clean = value => String(value || "")
        .replace(/\\s+/g, " ").trim();
    const owned = node => {
        const grant = clean(node?.textContent).match(
            /^(?:\\([^()]*\\)\\s*)?(?:gets?|gains?|becomes?)\\s+(.+?)(?:\\s+status)?[.!]?$/i
        );
        return !!grant && Array.from(
            node?.querySelectorAll?.('span[class^="utils_linkcolor"]') || []
        ).some(element => {
            const name = clean(element.textContent);
            return name === grant[1] && ownedStatuses.includes(name);
        });
    };
    const highlights = node => Array.from(
        node?.querySelectorAll?.('a, span[class^="utils_linkcolor"]') || []
    ).map(element => clean(element.textContent)).filter(Boolean);
    const lineValues = node => {
        const childLines = Array.from(node?.children || [])
            .filter(child => child.tagName !== "BR")
            .map(child => ({
                text: clean(child.textContent),
                owned: owned(child), highlights: highlights(child)
            }))
            .filter(line => line.text);
        if (childLines.length) return childLines;
        const text = clean(node?.textContent);
        return text ? [{text, owned: owned(node), highlights: highlights(node)}] : [];
    };
    const outcomes = Array.from(outcomeList.children || [])
        .map(group => {
            const children = Array.from(group.children || []);
            let label = "";
            let body = group;
            if (children.length >= 2) {
                label = clean(children[0].textContent);
                body = children[1];
            } else if (children.length === 1) {
                body = children[0];
            }
            return {label, lines: lineValues(body)};
        })
        .filter(item => item.lines.length);
    if (!outcomes.length) return null;
    return {
        title: clean(heading?.textContent || header.textContent)
            || clean(state.anchor?.textContent),
        outcomes
    };
};
state.ensureOpen = target => {
    if (!target || state.anchor !== target) return null;
    const outcome = state.install?.();
    if (outcome) return outcome;
    if (target.getAttribute("aria-expanded") !== "true") {
        target.click();
    }
    setTimeout(() => state.install?.(), 0);
    return null;
};
state.openAnchor = (target, index) => {
    if (!target) return state.chainInfo?.() || null;
    const previousAnchor = state.anchor;
    state.clearFocus?.();
    if (
        previousAnchor
        && previousAnchor !== target
        && previousAnchor.getAttribute("aria-expanded") === "true"
    ) {
        previousAnchor.click();
    }
    state.anchor = target;
    state.chainIndex = index;
    target.scrollIntoView({block: "start", behavior: "auto"});
    state.ensureOpen(target);
    setTimeout(() => state.ensureOpen?.(target), 200);
    setTimeout(() => state.ensureOpen?.(target), 600);
    return state.chainInfo();
};
state.navigate = direction => {
    const step = Number(direction);
    if (![-1, 1].includes(step)) return state.chainInfo();
    const index = state.chainIndex + step;
    if (index < 0 || index >= state.chainAnchors.length) {
        return state.chainInfo();
    }
    return state.openAnchor(state.chainAnchors[index], index);
};
state.clear = () => {
    const currentAnchor = state.anchor;
    const hadOutcome = Boolean(state.activeOutcome);
    state.clearFocus?.();
    if (
        currentAnchor
        && (
            hadOutcome
            || currentAnchor.getAttribute("aria-expanded") === "true"
        )
    ) {
        currentAnchor.click();
    }
    changed.forEach(([element, display]) => element.style.display = display);
    window.scrollTo(previousScroll.x, previousScroll.y);
    delete state.activeContainer;
    delete state.anchor;
    delete state.packetAnchor;
    delete state.chainAnchors;
    delete state.chainIndex;
    delete state.packetChainIndex;
    delete state.chainInfo;
    delete state.clearFocus;
    delete state.install;
    delete state.extract;
    delete state.ensureOpen;
    delete state.openAnchor;
    delete state.navigate;
    delete state.clear;
};
state.openAnchor(anchor, state.chainIndex);
return state.chainInfo();
"""

FOCUS_EVENT_LEGACY_JS = """
if (arguments[0].getAttribute("aria-expanded") !== "true") arguments[0].click();
arguments[0].scrollIntoView({block: "end", behavior: "smooth"});
arguments[0].parentElement.querySelectorAll(
    'div[data-tippy-root] span[class^="utils_linkcolor"]'
).forEach(element => {
    if (arguments[1].includes(element.textContent.trim())) element.style.color = "gray";
});
"""

EVENTS_WINDOW_RECT_JS = """
document.title = "Events | UmaLauncher";

if (window.UL_EVENT_RECT_TIMER) {
    clearTimeout(window.UL_EVENT_RECT_TIMER);
}
window.UL_SEND_EVENT_RECT = () => {
    const rect = {
        x: window.screenX,
        y: window.screenY,
        width: window.outerWidth,
        height: window.outerHeight
    };
    const serialized = JSON.stringify(rect);
    if (serialized !== window.UL_LAST_EVENT_SCREEN_RECT) {
        window.UL_LAST_EVENT_SCREEN_RECT = serialized;
        fetch("http://127.0.0.1:3150/events-window-rect", {
            method: "POST",
            body: serialized,
            headers: {"Content-Type": "text/plain"}
        }).catch(() => {});
    }
    window.UL_EVENT_RECT_TIMER = setTimeout(
        window.UL_SEND_EVENT_RECT,
        2000
    );
};
window.UL_EVENT_RECT_TIMER = setTimeout(
    window.UL_SEND_EVENT_RECT,
    2000
);
"""

EVENTS_WINDOW_OPTIONS_JS = """
document.title = "Events | UmaLauncher";
const allAtOnce = document.getElementById("allAtOnceCheckbox");
const expandEvents = document.getElementById("expandEventsCheckbox");
const onlyChoices = document.getElementById("onlyChoicesCheckbox");
if (!allAtOnce || !expandEvents || !onlyChoices) {
    return {ready: false};
}
if (!allAtOnce.checked) allAtOnce.click();
if (!expandEvents.checked) expandEvents.click();
if (onlyChoices.checked) onlyChoices.click();
return {
    ready: allAtOnce.checked
        && expandEvents.checked
        && !onlyChoices.checked,
    sourceCount: document.querySelectorAll(
        "#viewer-box-main div[id^='event-viewer-']"
    ).length
};
"""

EVENTS_WINDOW_SEARCH_JS = """
(() => {
    const normalize = value => String(value || "")
        .replace(/\\s+/g, " ")
        .trim()
        .toLocaleLowerCase();
    const previousInput = document.getElementById("ul-event-search-input");
    window.UL_EVENT_SEARCH_QUERY = String(
        window.UL_EVENT_SEARCH_QUERY
        ?? previousInput?.value
        ?? ""
    );
    window.UL_EVENT_SEARCH_OBSERVER?.disconnect?.();

    let style = document.getElementById("ul-event-search-style");
    if (!style) {
        style = document.createElement("style");
        style.id = "ul-event-search-style";
        style.textContent = `
            #ul-event-search-toolbar {
                position: sticky;
                top: 0;
                z-index: 110;
                display: grid;
                grid-template-columns: minmax(180px, 1fr) auto;
                gap: 6px 12px;
                align-items: center;
                margin: 0 10px 10px;
                padding: 10px;
                color: var(--c-text-main);
                background: color-mix(
                    in srgb,
                    var(--c-bg-main) 94%,
                    transparent
                );
                border: 1px solid var(--c-outline-neutral);
                border-radius: 6px;
                box-shadow: var(--c-shadow-low);
                backdrop-filter: blur(5px);
            }
            #ul-event-search-label {
                grid-column: 1 / -1;
                font-size: 0.875rem;
                font-weight: 700;
            }
            #ul-event-search-input {
                min-width: 0;
                width: 100%;
                box-sizing: border-box;
                padding: 8px 10px;
                border: 1px solid var(--c-outline-neutral);
                border-radius: 5px;
                color: var(--c-text-main);
                background: var(--c-bg-alt);
                font: inherit;
            }
            #ul-event-search-input:focus {
                outline: 2px solid var(--c-topnav);
                outline-offset: 1px;
            }
            #ul-event-search-count {
                min-width: 76px;
                text-align: right;
                white-space: nowrap;
                font-size: 0.875rem;
            }
            #ul-event-search-notice {
                grid-column: 1 / -1;
                color: var(--c-text-subtle, #d6a85f);
                font-size: 0.8rem;
                line-height: 1.35;
            }
            #ul-event-search-notice[hidden] {
                display: none !important;
            }
            .ul-event-search-hidden {
                display: none !important;
            }
            @media (max-width: 560px) {
                #ul-event-search-toolbar {
                    grid-template-columns: 1fr;
                }
                #ul-event-search-count {
                    text-align: left;
                }
            }
        `;
        document.head.appendChild(style);
    }

    let textCache = new WeakMap();
    const collectText = node => {
        if (!node) return "";
        const cached = textCache.get(node);
        if (cached !== undefined) return cached;
        const values = [node.textContent || ""];
        node.querySelectorAll?.(
            "[aria-label], [title], img[alt]"
        ).forEach(element => {
            values.push(
                element.getAttribute("aria-label") || "",
                element.getAttribute("title") || "",
                element.getAttribute("alt") || ""
            );
        });
        const text = normalize(values.join(" "));
        textCache.set(node, text);
        return text;
    };

    const setText = (element, text) => {
        if (element && element.textContent !== text) {
            element.textContent = text;
        }
    };

    const ensureOptions = () => {
        const allAtOnce = document.getElementById(
            "allAtOnceCheckbox"
        );
        const expandEvents = document.getElementById(
            "expandEventsCheckbox"
        );
        const onlyChoices = document.getElementById(
            "onlyChoicesCheckbox"
        );
        if (allAtOnce && !allAtOnce.checked) allAtOnce.click();
        if (expandEvents && !expandEvents.checked) {
            expandEvents.click();
        }
        if (onlyChoices?.checked) onlyChoices.click();
        document.querySelectorAll(
            "#viewer-box-main div[id^='event-viewer-'] input[type='checkbox']"
        ).forEach(input => {
            if (!input.closest("section") && !input.checked) input.click();
        });
    };

    const ensureToolbar = () => {
        const viewer = document.getElementById("viewer-box-main");
        if (!viewer) return null;

        let toolbar = document.getElementById(
            "ul-event-search-toolbar"
        );
        if (!toolbar) {
            toolbar = document.createElement("section");
            toolbar.id = "ul-event-search-toolbar";
            toolbar.setAttribute("aria-label", "Event search");

            const label = document.createElement("label");
            label.id = "ul-event-search-label";
            label.htmlFor = "ul-event-search-input";
            label.textContent = "Search all events";

            const input = document.createElement("input");
            input.id = "ul-event-search-input";
            input.type = "search";
            input.placeholder = "Title, outcome, reward, trainee, support, or scenario";
            input.autocomplete = "off";
            input.value = window.UL_EVENT_SEARCH_QUERY;
            input.addEventListener("input", () => {
                window.UL_EVENT_SEARCH_QUERY = input.value;
                queueApply();
            });

            const count = document.createElement("output");
            count.id = "ul-event-search-count";
            count.setAttribute("aria-live", "polite");

            const notice = document.createElement("div");
            notice.id = "ul-event-search-notice";
            notice.setAttribute("role", "status");
            notice.hidden = true;

            toolbar.append(label, input, count, notice);
        }
        if (toolbar.nextElementSibling !== viewer) {
            viewer.before(toolbar);
        }
        const input = toolbar.querySelector(
            "#ul-event-search-input"
        );
        if (
            input
            && input !== document.activeElement
            && input.value !== window.UL_EVENT_SEARCH_QUERY
        ) {
            input.value = window.UL_EVENT_SEARCH_QUERY;
        }
        return {viewer, toolbar};
    };

    const stableEventMarkers = source => Array.from(
        source.querySelectorAll(
            "[data-event-id], [data-training-event-id], "
            + "[data-event-name]"
        )
    );

    const eventEntryForMarker = (marker, source) => {
        let candidate = marker;
        while (
            candidate
            && candidate.parentElement
            && candidate.parentElement.parentElement !== source
        ) {
            candidate = candidate.parentElement;
        }
        return candidate?.parentElement?.parentElement === source
            ? candidate
            : null;
    };

    const validEventEntry = entry => {
        // Expanded cards now have one wrapper child, rather than
        // a title and rewards directly under the card.
        if (entry?.matches("section") && entry.querySelector("h3")) {
            const header = entry.querySelector("h3").parentElement;
            return Boolean(collectText(header.nextElementSibling));
        }
        const children = Array.from(entry?.children || []);
        if (children.length < 2) return false;
        return Boolean(
            collectText(children[0])
            && normalize(children.slice(1).map(
                child => collectText(child)
            ).join(" "))
        );
    };

    const eventEntries = source => {
        const stableEntries = stableEventMarkers(source)
            .map(marker => eventEntryForMarker(marker, source))
            .filter(validEventEntry);
        const structuralEntries = [];
        // GameTora's expanded layout keeps the source header as
        // the first child. Each following category list is a
        // direct child, and its direct children are event cards
        // with a title followed by one or more outcome blocks.
        Array.from(source.children || []).slice(1).forEach(group => {
            Array.from(group.children || []).forEach(entry => {
                if (validEventEntry(entry)) {
                    structuralEntries.push(entry);
                }
            });
        });
        return Array.from(new Set([
            ...stableEntries,
            ...structuralEntries
        ]));
    };

    const categoryContext = (entry, source) => {
        const group = entry?.parentElement;
        if (!group || group.parentElement !== source) {
            return {group: null, label: null, text: ""};
        }
        const label = group.previousElementSibling;
        if (!label || label.parentElement !== source) {
            return {group, label: null, text: ""};
        }
        return {group, label, text: collectText(label)};
    };

    window.UL_APPLY_EVENT_SEARCH = () => {
        document.title = "Events | UmaLauncher";
        ensureOptions();
        const mounted = ensureToolbar();
        if (!mounted) return false;

        const {viewer, toolbar} = mounted;
        attachObserver(viewer);
        const count = toolbar.querySelector(
            "#ul-event-search-count"
        );
        const notice = toolbar.querySelector(
            "#ul-event-search-notice"
        );
        const query = normalize(window.UL_EVENT_SEARCH_QUERY);
        const tokens = query ? query.split(" ").filter(Boolean) : [];
        const matches = text => tokens.every(
            token => text.includes(token)
        );
        const categoryKeywords = new Set(["event", "events"]);
        const categoryQueryTokens = tokens.filter(
            token => !categoryKeywords.has(token)
        );
        const hasCategoryKeyword = (
            categoryQueryTokens.length !== tokens.length
        );
        const sources = Array.from(viewer.querySelectorAll(
            "div[id^='event-viewer-']"
        ));

        let totalEvents = 0;
        let visibleEvents = 0;
        const indexedSources = sources.map(source => {
            const entries = eventEntries(source);
            totalEvents += entries.length;
            return {source, entries};
        });

        if (!sources.length) {
            notice.hidden = true;
            setText(count, "Loading events…");
            return true;
        }

        if (!totalEvents) {
            let visibleSources = 0;
            indexedSources.forEach(({source}) => {
                const visible = !tokens.length
                    || matches(collectText(source));
                source.classList.toggle(
                    "ul-event-search-hidden",
                    !visible
                );
                if (visible) visibleSources += 1;
            });
            notice.hidden = false;
            setText(
                notice,
                "Limited filtering: GameTora's event layout changed, "
                + "so results are filtered by source section."
            );
            setText(
                count,
                tokens.length
                    ? `${visibleSources} result${visibleSources === 1 ? "" : "s"}`
                    : `${visibleSources} source${visibleSources === 1 ? "" : "s"}`
            );
            return true;
        }

        notice.hidden = true;
        indexedSources.forEach(({source, entries}) => {
            const sourceText = collectText(
                source.firstElementChild
            );
            let sourceMatches = 0;
            const categoryVisibility = new Map();
            entries.forEach(entry => {
                const category = categoryContext(entry, source);
                const generalText = (
                    `${sourceText} ${collectText(entry)}`
                );
                const generalMatch = matches(generalText);
                const mixedMatch = !hasCategoryKeyword && tokens.every(
                    token => generalText.includes(token)
                        || category.text.includes(token)
                );
                const categoryIntentMatch = hasCategoryKeyword
                    && categoryQueryTokens.length > 0
                    && categoryQueryTokens.some(
                        token => category.text.includes(token)
                    )
                    && categoryQueryTokens.every(
                        token => category.text.includes(token)
                            || generalText.includes(token)
                    );
                const visible = !tokens.length
                    || generalMatch
                    || mixedMatch
                    || categoryIntentMatch;
                entry.classList.toggle(
                    "ul-event-search-hidden",
                    !visible
                );
                if (category.group) {
                    const current = categoryVisibility.get(
                        category.group
                    );
                    categoryVisibility.set(category.group, {
                        label: category.label,
                        visible: Boolean(current?.visible || visible)
                    });
                }
                if (visible) {
                    sourceMatches += 1;
                    visibleEvents += 1;
                }
            });
            categoryVisibility.forEach((category, group) => {
                group.classList.toggle(
                    "ul-event-search-hidden",
                    !category.visible
                );
                category.label?.classList.toggle(
                    "ul-event-search-hidden",
                    !category.visible
                );
            });
            source.classList.toggle(
                "ul-event-search-hidden",
                sourceMatches === 0
            );
        });
        setText(
            count,
            tokens.length
                ? `${visibleEvents} result${visibleEvents === 1 ? "" : "s"}`
                : `${totalEvents} event${totalEvents === 1 ? "" : "s"}`
        );
        return true;
    };

    let applyQueued = false;
    const queueApply = () => {
        if (applyQueued) return;
        applyQueued = true;
        requestAnimationFrame(() => {
            applyQueued = false;
            window.UL_APPLY_EVENT_SEARCH?.();
        });
    };
    if (window.UL_EVENT_SEARCH_KEY_HANDLER) {
        document.removeEventListener(
            "keydown",
            window.UL_EVENT_SEARCH_KEY_HANDLER,
            true
        );
    }
    window.UL_EVENT_SEARCH_KEY_HANDLER = event => {
        const target = event.target;
        const isEditing = target instanceof HTMLElement && (
            target.isContentEditable
            || target.tagName === "INPUT"
            || target.tagName === "TEXTAREA"
            || target.tagName === "SELECT"
        );
        if (
            event.defaultPrevented
            || event.isComposing
            || event.ctrlKey
            || event.metaKey
            || event.altKey
            || isEditing
            || event.key.length !== 1
            || event.key === " "
        ) {
            return;
        }

        const mounted = ensureToolbar();
        const input = mounted?.toolbar.querySelector(
            "#ul-event-search-input"
        );
        if (!input || input.disabled) return;

        event.preventDefault();
        input.focus({preventScroll: true});
        const start = input.selectionStart ?? input.value.length;
        const end = input.selectionEnd ?? start;
        input.setRangeText(event.key, start, end, "end");
        input.dispatchEvent(new Event("input", {bubbles: true}));
    };
    document.addEventListener(
        "keydown",
        window.UL_EVENT_SEARCH_KEY_HANDLER,
        true
    );
    window.UL_EVENT_SEARCH_OBSERVER = new MutationObserver(records => {
        const toolbar = document.getElementById("ul-event-search-toolbar");
        if (
            toolbar
            && records.every(
                record => toolbar.contains(record.target)
            )
        ) {
            return;
        }
        textCache = new WeakMap();
        queueApply();
    });
    let observedTarget = null;
    const attachObserver = target => {
        if (!target || observedTarget === target) return;
        window.UL_EVENT_SEARCH_OBSERVER.disconnect();
        window.UL_EVENT_SEARCH_OBSERVER.observe(
            target,
            {childList: true, subtree: true, characterData: true}
        );
        observedTarget = target;
    };
    attachObserver(
        document.getElementById("viewer-box-main")
            || document.getElementById("__next")
            || document.body
    );
    window.UL_QUEUE_EVENT_SEARCH = queueApply;
    window.UL_APPLY_EVENT_SEARCH();
    setTimeout(queueApply, 100);
    setTimeout(queueApply, 500);
})();
"""

LEGACY_HELPER_OVERLAY_JS = """
if (window.UL_OVERLAY) {
    window.UL_OVERLAY.remove();
}
window.UL_OVERLAY = document.createElement("div");
window.GT_PAGE = document.getElementById("__next");
window.OVERLAY_HEIGHT = "15rem";
window.UL_OVERLAY.style.height = "max_content";
window.UL_OVERLAY.style.width = "100%";
window.UL_OVERLAY.style.padding = "0.5rem 0";
window.UL_OVERLAY.style.position = "fixed";
window.UL_OVERLAY.style.bottom = "100%";
window.UL_OVERLAY.style.zIndex = 100;
window.UL_OVERLAY.style.backgroundColor = "var(--c-bg-main)";
window.UL_OVERLAY.style.borderBottom = "2px solid var(--c-topnav)";

var ul_data = document.createElement("div");
ul_data.id = "ul-data";
window.UL_OVERLAY.appendChild(ul_data);
window.UL_OVERLAY.ul_data = ul_data;

ul_data.style.display = "flex";
ul_data.style.alignItems = "center";
ul_data.style.justifyContent = "center";
ul_data.style.flexDirection = "column";
ul_data.style.gap = "0.5rem";
ul_data.style.fontSize = "0.9rem";

var ul_dropdown = document.createElement("div");
ul_dropdown.id = "ul-dropdown";
ul_dropdown.classList.add("ul-overlay-button");
ul_dropdown.style = "position: fixed;right: 0;top: 0;width: 3rem;height: 1.6rem;background-color: var(--c-bg-main);text-align: center;z-index: 101;line-height: 1.5rem;border-left: 2px solid var(--c-topnav);border-bottom: 2px solid var(--c-topnav);border-bottom-left-radius: 0.5rem;cursor: pointer;";
ul_dropdown.textContent = "⯅";
window.UL_OVERLAY.appendChild(ul_dropdown);

var ul_skills = document.createElement("div");
ul_skills.id = "ul-skills";
ul_skills.classList.add("ul-overlay-button");
ul_skills.style = "position: fixed; right: 50px; top: 0; width: 3.5rem; height: 1.6rem; background-color: var(--c-bg-main); text-align: center; z-index: 101; line-height: 1.5rem; border-left: 2px solid var(--c-topnav); border-bottom: 2px solid var(--c-topnav); border-right: 2px solid var(--c-topnav); border-bottom-left-radius: 0.5rem; border-bottom-right-radius: 0.5rem; cursor: pointer; transition: top 0.5s ease 0s;";
ul_skills.textContent = "Skills";
window.UL_OVERLAY.appendChild(ul_skills);

var ul_schedule = document.createElement("div");
ul_schedule.id = "ul-schedule";
ul_schedule.classList.add("ul-overlay-button");
ul_schedule.style = "position: fixed; right: 108px; top: 0; width: 4.5rem; height: 1.6rem; background-color: var(--c-bg-main); text-align: center; z-index: 101; line-height: 1.5rem; border-left: 2px solid var(--c-topnav); border-bottom: 2px solid var(--c-topnav); border-right: 2px solid var(--c-topnav); border-bottom-left-radius: 0.5rem; border-bottom-right-radius: 0.5rem; cursor: pointer; transition: top 0.5s ease 0s;";
ul_schedule.textContent = "Sched";
window.UL_OVERLAY.appendChild(ul_schedule);

var ul_topmost_div = document.createElement("div");
ul_topmost_div.classList.add("ul-overlay-button");
ul_topmost_div.style = "position: fixed; right: 182px; top: 0; width: 9rem; height: 1.6rem; background-color: var(--c-bg-main); text-align: center; z-index: 101; line-height: 1.5rem; border-left: 2px solid var(--c-topnav); border-bottom: 2px solid var(--c-topnav); border-right: 2px solid var(--c-topnav); border-bottom-left-radius: 0.5rem; border-bottom-right-radius: 0.5rem; transition: top 0.5s ease 0s;";
ul_topmost_div.id = "ul-topmost-div";

var ul_topmost = document.createElement("input");
ul_topmost.id = "ul-topmost";
ul_topmost.type = "checkbox";
ul_topmost.checked = Boolean(arguments[1]);
ul_topmost.style = "cursor: pointer;";
ul_topmost.classList.add("ul-overlay-button");

var ul_topmost_label = document.createElement("label");
ul_topmost_label.setAttribute("for", "ul-topmost");
ul_topmost_label.textContent = "Top";
ul_topmost_label.id = "ul-topmost-label";
ul_topmost_label.style = "cursor: pointer;";

ul_topmost_div.appendChild(ul_topmost);
ul_topmost_div.appendChild(ul_topmost_label);

var ul_pair = document.createElement("input");
ul_pair.id = "ul-pair";
ul_pair.type = "checkbox";
ul_pair.checked = Boolean(arguments[2]);
ul_pair.style = "cursor: pointer; margin-left: 0.75rem;";
ul_pair.classList.add("ul-overlay-button");

var ul_pair_label = document.createElement("label");
ul_pair_label.setAttribute("for", "ul-pair");
ul_pair_label.textContent = "Pair";
ul_pair_label.id = "ul-pair-label";
ul_pair_label.style = "cursor: pointer;";

ul_topmost_div.appendChild(ul_pair);
ul_topmost_div.appendChild(ul_pair_label);
window.UL_OVERLAY.appendChild(ul_topmost_div);

window.set_schedule_button_enabled = function(enabled) {
    ul_schedule.style.display = enabled ? "" : "none";
    ul_topmost_div.style.right = enabled ? "182px" : "108px";
    if (!enabled) {
        ul_schedule.style.filter = "";
        if (window.await_schedule_window_timeout) {
            clearTimeout(window.await_schedule_window_timeout);
            window.await_schedule_window_timeout = null;
        }
    }
};
window.set_schedule_button_enabled(arguments[0]);

window.hide_overlay = function() {
    window.UL_DATA.expanded = false;
    document.getElementById("ul-dropdown").textContent = "⯆";
    [...document.querySelectorAll(".ul-overlay-button")].forEach(div => {
        div.style.top = "-2px";
    });
    window.GT_PAGE.style.paddingTop = "0";
    window.UL_OVERLAY.style.bottom = "100%";
};

window.expand_overlay = function() {
    window.UL_DATA.expanded = true;

    var height = window.UL_OVERLAY.offsetHeight;
    window.OVERLAY_HEIGHT = height + "px";

    document.getElementById("ul-dropdown").textContent = "⯅";
    [...document.querySelectorAll(".ul-overlay-button")].forEach(div => {
        div.style.top = "calc(" + window.OVERLAY_HEIGHT + " - 2px)";
    });
    window.GT_PAGE.style.paddingTop = window.OVERLAY_HEIGHT;
    window.UL_OVERLAY.style.bottom = "calc(100% - " + window.OVERLAY_HEIGHT + ")";
};

ul_dropdown.addEventListener("click", function() {
    if (window.UL_DATA.expanded) {
        window.hide_overlay();
    } else {
        window.expand_overlay();
    }
});

window.UL_DATA = {
    energy: 100,
    max_energy: 100,
    table: "",
    expanded: true
};

document.body.prepend(window.UL_OVERLAY);

window.UL_OVERLAY.querySelector("#ul-dropdown").style.transition = "top 0.5s";
window.UL_OVERLAY.style.transition = "bottom 0.5s";
window.GT_PAGE.style.transition = "padding-top 0.5s";

window.update_overlay = function() {
    window.UL_OVERLAY.ul_data.replaceChildren();
    window.UL_OVERLAY.ul_data.insertAdjacentHTML("afterbegin", window.UL_DATA.overlay_html);
    if (window.UL_DATA.expanded) {
        window.expand_overlay();
    }
};

// Skill window.
window.await_skill_window_timeout = null;
window.await_skill_window = function() {
    if (window.await_skill_window_timeout !== null) return;
    window.await_skill_window_timeout = setTimeout(window.skill_window_opened, 30000);
    ul_skills.setAttribute('aria-busy', 'true');
    ul_skills.style.filter = "brightness(0.5)";
    fetch('http://127.0.0.1:3150/open-skill-window', { method: 'POST' })
        .then(response => { if (!response.ok) window.skill_window_opened(); })
        .catch(window.skill_window_opened);
};
window.skill_window_opened = function() {
    clearTimeout(window.await_skill_window_timeout);
    window.await_skill_window_timeout = null;
    ul_skills.removeAttribute('aria-busy');
    ul_skills.style.filter = "";
};
ul_skills.addEventListener("click", window.await_skill_window);

// Trackblazer Schedule window.
window.await_schedule_window_timeout = null;
window.await_schedule_window = function() {
    window.await_schedule_window_timeout = setTimeout(function() {
        ul_schedule.style.filter = "";
    }, 15000);

    ul_schedule.style.filter = "brightness(0.5)";
    fetch('http://127.0.0.1:3150/open-schedule-window', { method: 'POST' });
};
window.schedule_window_opened = function() {
    if (window.await_schedule_window_timeout) {
        clearTimeout(window.await_schedule_window_timeout);
    }
    ul_schedule.style.filter = "";
};
ul_schedule.addEventListener("click", window.await_schedule_window);

// Top and game-pairing toggles
window.await_topmost = function() {
    var checkbox = document.getElementById("ul-topmost");
    fetch('http://127.0.0.1:3150/topmost', { method: 'POST', body: checkbox.checked, headers: { 'Content-Type': 'text/plain' } });
};
ul_topmost.addEventListener("click", window.await_topmost);

window.await_pair = function() {
    var checkbox = document.getElementById("ul-pair");
    fetch('http://127.0.0.1:3150/pair', { method: 'POST', body: checkbox.checked, headers: { 'Content-Type': 'text/plain' } });
};
ul_pair.addEventListener("click", window.await_pair);

window.send_screen_rect = function() {
    let rect = {
        'x': window.screenX,
        'y': window.screenY,
        'width': window.outerWidth,
        'height': window.outerHeight
    };
    let serializedRect = JSON.stringify(rect);
    if (serializedRect !== window.UL_LAST_SCREEN_RECT) {
        window.UL_LAST_SCREEN_RECT = serializedRect;
        fetch('http://127.0.0.1:3150/helper-window-rect', { method: 'POST', body: serializedRect, headers: { 'Content-Type': 'text/plain' } });
    }
    setTimeout(window.send_screen_rect, 2000);
};
setTimeout(window.send_screen_rect, 2000);
"""

ENABLE_ALL_AT_ONCE_JS = """
let checkbox = document.getElementById("allAtOnceCheckbox");
if (checkbox && !checkbox.checked) {
    checkbox.click();
}
"""

SKILL_WINDOW_BRIDGE_JS = """
const skillWindowToken = arguments[0];
const stopUrl = 'http://127.0.0.1:3150/stop-skill-simulation';
// The regular Selenium health check can be blocked in the training helper.
window.addEventListener('pagehide', () => {
    if (!navigator.sendBeacon?.(stopUrl, skillWindowToken)) {
        fetch(stopUrl, { method: 'POST', body: skillWindowToken, keepalive: true }).catch(() => {});
    }
}, { once: true });
window.ulSkillWindowUpdate = async (selection) => {
    try {
        const response = await fetch('http://127.0.0.1:3150/skill-window-plan', {
            method: 'POST', body: selection ? JSON.stringify(selection) : undefined,
            headers: {'Content-Type': 'text/plain'}
        });
        if (!response.ok) throw new Error('UmaLauncher could not update the skill plan');
        return response.status === 204 ? null : await response.json();
    } catch (error) {
        if (selection) throw error;
        window.setLauncherDataError(error.message);
    }
};
let pendingCommand = null;
window.ulSkillWindowAck = status => {
    if (!pendingCommand || (pendingCommand === 'stop' && !['error', 'stopped'].includes(status))) return;
    pendingCommand = null;
    const button = document.getElementById('launcherRun');
    if (button) button.disabled = false;
};
async function sendSkillCommand(command, url) {
    if (pendingCommand) return;
    pendingCommand = command;
    const button = document.getElementById('launcherRun');
    if (button) {
        button.disabled = true;
        button.textContent = command === 'stop' ? 'Stopping…' : 'Starting…';
    }
    try {
        const response = await fetch(url, { method: 'POST', body: skillWindowToken });
        if (!response.ok) throw new Error('UmaLauncher could not ' + command + ' the simulation');
    } catch (error) {
        window.ulSkillWindowAck('error');
        window.setLauncherStatus('error', error.message);
    }
}
window.ulSkillWindowRun = () => sendSkillCommand('start', 'http://127.0.0.1:3150/rerun-skill-simulation');
window.ulSkillWindowStop = () => sendSkillCommand('stop', stopUrl);
window.send_screen_rect = function() {
    const rect = {x: screenX, y: screenY, width: outerWidth, height: outerHeight};
    const serialized = JSON.stringify(rect);
    if (serialized !== window.UL_LAST_SCREEN_RECT) {
        window.UL_LAST_SCREEN_RECT = serialized;
        fetch('http://127.0.0.1:3150/skills-window-rect', {
            method: 'POST', body: serialized, headers: {'Content-Type': 'text/plain'}
        }).catch(() => {});
    }
    setTimeout(window.send_screen_rect, 2000);
};
setTimeout(window.send_screen_rect, 2000);
"""

SKILL_WINDOW_SELECTION_JS = """
if (!['getLauncherSelection', 'updateLauncherRating', 'loadLauncherData']
    .every(name => typeof window[name] === 'function')) return null;
// The game may switch running styles during training. Use the trainee's style
// only to initialize the window, so a packet cannot invalidate a running or
// completed Ace evaluation. The visualizer still applies user overrides.
const [careerId, traineeStyle] = arguments;
if (window.ulSkillStyleDefault?.careerId !== careerId) {
    window.ulSkillStyleDefault = {careerId, style: traineeStyle};
}
const selection = window.getLauncherSelection(careerId, window.ulSkillStyleDefault.style, null,
    {racePools: true, raceScenarios: true, publishedProfiles: true, fixedSeasonPools: true,
     soloSimulation: true});
return selection && {...selection, streamProgress: typeof window.loadLauncherProgress === 'function'};
"""

SKILL_WINDOW_OFFERS_JS = """
// Initialize the Ace table without a simulation. Keep existing results and
// live previews when the trainee's offers or prices change.
if (arguments[1]) window.loadLauncherData(arguments[0]);
return window.updateLauncherRating(arguments[0]);
"""

SKILL_WINDOW_STATUS_JS = """
window.ulSkillWindowAck?.(arguments[0]);
if (typeof window.setLauncherStatus === 'function') {
    window.setLauncherStatus(arguments[0], arguments[1] || '');
} else {
    const summary = document.getElementById('summaryStrip');
    if (summary) summary.textContent = arguments[1] || 'Bashin launcher integration unavailable';
}
"""

SCHEDULE_WINDOW_INIT_JS = """
window.send_screen_rect = function() {
    let rect = {
        'x': window.screenX,
        'y': window.screenY,
        'width': window.outerWidth,
        'height': window.outerHeight
    };
    let serializedRect = JSON.stringify(rect);
    if (serializedRect !== window.UL_LAST_SCREEN_RECT) {
        window.UL_LAST_SCREEN_RECT = serializedRect;
        fetch('http://127.0.0.1:3150/schedule-window-rect', { method: 'POST', body: serializedRect, headers: { 'Content-Type': 'text/plain' } });
    }
    setTimeout(window.send_screen_rect, 2000);
};
setTimeout(window.send_screen_rect, 2000);

if (window.clearCompletedRaces) {
    window.clearCompletedRaces();
}
"""

DARK_MODE_JS = """
localStorage.setItem('theme', 'dark');
document.documentElement.setAttribute('data-theme', 'dark');
document.documentElement.style.colorScheme = 'dark';
"""

COOKIE_BANNER_HIDER_JS = """
if (!document.getElementById('ul-cookie-hider')) {
    let style = document.createElement('style');
    style.id = 'ul-cookie-hider';
    style.innerHTML = '#adnote { display: none !important; }';
    document.head.appendChild(style);
}
"""

AD_BANNER_HIDER_JS = """
const isTrainingHelper = Boolean(arguments[0]);
if (!document.getElementById('ul-ad-hider')) {
    let style = document.createElement('style');
    style.id = 'ul-ad-hider';
    style.innerHTML = `
        .top-ad,
        .footer-ad,
        .publift-widget-sticky_footer-container,
        [class*="publift"] {
            display: none !important;
        }
    `;
    document.head.appendChild(style);
}

window.UL_HIDE_DYNAMIC_ADS = () => {
    if (!isTrainingHelper) return;
    let pageMain = document.querySelector("[id^='styles_page-main_']");
    let content = pageMain?.children?.[1];
    let supportPromo = content?.children?.[content.childElementCount - 1];
    if (supportPromo) supportPromo.style.display = "none";
};

window.UL_CLOSE_TRANSIENTS = (includeEvents) => {
    if (!includeEvents) return;
    document.getElementById("ul-event-focus-state")?.clear?.();
    document.querySelectorAll(
        "div[id^='event-viewer-'] button[class^='sc-'][aria-expanded=true], " +
        "div[class^='compatibility_result_box_'] button[class^='sc-'][aria-expanded=true]"
    ).forEach(element => element.click());
};

if (!window.UL_AD_OBSERVER) {
    let cleanupQueued = false;
    window.UL_AD_OBSERVER = new MutationObserver(() => {
        if (cleanupQueued) return;
        cleanupQueued = true;
        requestAnimationFrame(() => {
            cleanupQueued = false;
            window.UL_HIDE_DYNAMIC_ADS();
        });
    });
    window.UL_AD_OBSERVER.observe(document.documentElement, {
        childList: true,
        subtree: true
    });
}
window.UL_HIDE_DYNAMIC_ADS();
"""
