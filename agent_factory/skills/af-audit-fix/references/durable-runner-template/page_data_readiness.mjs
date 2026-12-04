// Page data has a request lifetime, not an age limit: slow JSON still owns the
// record shown by the page. Only an explicit streaming response is long-lived.
const PAGE_RESOURCES = new Set(["document", "script", "stylesheet", "fetch", "xhr"]);

export function createPageDataTracker(origin) {
  const pending = new Map();
  const documents = new Map();
  let sequence = 0;
  return {
    requested(request, mainDocumentNavigation = false) {
      const boundary = ++sequence;
      if (new URL(request.url()).origin === origin && PAGE_RESOURCES.has(request.resourceType())) pending.set(request, boundary);
      if (mainDocumentNavigation) documents.set(request, { url: request.url(), boundary });
    },
    finished(request) { pending.delete(request); },
    failed(request) { pending.delete(request); documents.delete(request); },
    committedMainDocument(url) {
      const incoming = [...documents.values()].filter((document) => document.url === url).at(-1);
      if (!incoming) return;
      // A committed replacement cannot display an older document's data. Keep
      // the incoming document itself and every newer script/fetch lifetime.
      for (const [request, boundary] of pending) if (boundary < incoming.boundary) pending.delete(request);
      for (const [request, document] of documents) if (document.boundary <= incoming.boundary) documents.delete(request);
    },
    responded(request, contentType) {
      if (contentType.split(";", 1)[0]?.trim().toLowerCase() === "text/event-stream") pending.delete(request);
    },
    count() { return pending.size; },
  };
}

/** DOMContentLoaded is a committed main-document lifecycle event, unlike
 * framenavigated which also fires for SPA URL changes. Subframe loads do not
 * emit it on Page. Waiting until this event is conservative while parsing. */
export function trackPageData(page, origin) {
  const tracker = createPageDataTracker(origin);
  page.on("request", (request) => tracker.requested(request, request.isNavigationRequest() && request.frame() === page.mainFrame()));
  page.on("requestfinished", (request) => tracker.finished(request));
  page.on("requestfailed", (request) => tracker.failed(request));
  page.on("response", (response) => tracker.responded(response.request(), response.headers()["content-type"] ?? ""));
  page.on("domcontentloaded", () => tracker.committedMainDocument(page.url()));
  return tracker;
}
