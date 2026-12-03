import { useEffect } from "react";
/** Arrow-key navigation for a remote control; text fields retain normal editing. */
export function useSpatialNavigation() {
  useEffect(() => {
    function key(event: KeyboardEvent) {
      if (
        event.defaultPrevented ||
        event.altKey ||
        event.ctrlKey ||
        event.metaKey ||
        !["ArrowLeft", "ArrowRight", "ArrowUp", "ArrowDown"].includes(event.key)
      )
        return;
      const active = document.activeElement as HTMLElement | null;
      if (
        active?.matches('input,textarea,select,[contenteditable="true"],video')
      )
        return;
      const dialog = document.querySelector("dialog[open]") || document;
      const nodes = Array.from(
        dialog.querySelectorAll<HTMLElement>(
          'button:not(:disabled),a[href],[tabindex="0"]',
        ),
      ).filter(
        (n) =>
          n.getClientRects().length > 0 &&
          n.getAttribute("aria-hidden") !== "true",
      );
      if (!nodes.length) return;
      if (!active || !nodes.includes(active)) {
        nodes[0].focus();
        event.preventDefault();
        return;
      }
      const a = active.getBoundingClientRect(),
        ax = a.x + a.width / 2,
        ay = a.y + a.height / 2;
      const horizontal =
          event.key === "ArrowLeft" || event.key === "ArrowRight",
        positive = event.key === "ArrowRight" || event.key === "ArrowDown";
      let selected: HTMLElement | undefined,
        best = Infinity;
      for (const node of nodes) {
        if (node === active) continue;
        const b = node.getBoundingClientRect(),
          dx = b.x + b.width / 2 - ax,
          dy = b.y + b.height / 2 - ay,
          along = horizontal ? dx : dy,
          across = horizontal ? dy : dx;
        if ((positive ? along : -along) <= 1) continue;
        const score = Math.abs(along) + Math.abs(across) * 2;
        if (score < best) {
          selected = node;
          best = score;
        }
      }
      if (selected) {
        event.preventDefault();
        selected.focus();
        selected.scrollIntoView?.({ block: "nearest", inline: "nearest" });
      }
    }
    document.addEventListener("keydown", key);
    return () => document.removeEventListener("keydown", key);
  }, []);
}
