// Tiny history-API router (no dependency).

export const routes = ["/", "/trends", "/training", "/coach", "/settings"] as const;
export type Route = (typeof routes)[number];

function normalise(path: string): Route {
  const clean = path.replace(/\/+$/, "") || "/";
  return (routes as readonly string[]).includes(clean) ? (clean as Route) : "/";
}

class Router {
  path = $state<Route>(normalise(location.pathname));
  query = $state(new URLSearchParams(location.search));

  constructor() {
    window.addEventListener("popstate", () => {
      this.path = normalise(location.pathname);
      this.query = new URLSearchParams(location.search);
    });
  }

  go(to: string, replace = false): void {
    const url = new URL(to, location.origin);
    if (url.origin !== location.origin) return; // never navigate off-site
    const route = normalise(url.pathname);
    const target = route + url.search;
    if (replace) history.replaceState(null, "", target);
    else history.pushState(null, "", target);
    this.path = route;
    this.query = new URLSearchParams(url.search);
    window.scrollTo({ top: 0 });
  }
}

export const router = new Router();

/** Svelte attachment: route clicks on internal links without a page load. */
export function link(node: HTMLAnchorElement): () => void {
  const handler = (e: MouseEvent) => {
    if (e.defaultPrevented || e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
    const href = node.getAttribute("href");
    if (!href || !href.startsWith("/")) return;
    e.preventDefault();
    router.go(href);
  };
  node.addEventListener("click", handler);
  return () => node.removeEventListener("click", handler);
}
