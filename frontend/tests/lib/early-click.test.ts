import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { keepOnlyServerClicks, repeatEarlyClick } from "@/lib/early-click";
import { runInlineScript } from "@tests/support/inline-script";

const button = (name: string) => document.querySelector<HTMLButtonElement>(`[aria-label="${name}"]`)!;

/** Listens at the root element, as React does. */
function listenAsReact() {
  const heard: (string | null)[] = [];
  document.getElementById("root")!.addEventListener("click", (event) => {
    heard.push((event.target as Element).closest("button, a")!.getAttribute("aria-label"));
  });
  return heard;
}

describe("a click before the app holds the page", () => {
  let heard: (string | null)[];

  beforeEach(() => {
    document.body.innerHTML = `
      <button aria-label="outside"></button>
      <div id="root">
        <button aria-label="language"><span>EN</span></button>
        <button aria-label="theme"></button>
        <a href="#main" aria-label="link">Link</a>
      </div>`;
    heard = listenAsReact();
    runInlineScript();
  });

  afterEach(() => {
    repeatEarlyClick();
    document.body.innerHTML = "";
    document.documentElement.className = "";
  });

  it("is made again, once, when the app holds the page", () => {
    button("language").querySelector("span")!.click();
    expect(heard).toEqual([]);

    repeatEarlyClick();
    repeatEarlyClick();

    expect(heard).toEqual(["language"]);
  });

  it("counts once for an impatient person, and for the last button", () => {
    button("theme").click();
    button("language").click();
    button("language").click();

    repeatEarlyClick();

    expect(heard).toEqual(["language"]);
  });

  it("goes to the button in the same place when the app has drawn the page anew", () => {
    keepOnlyServerClicks(document.getElementById("root")!);
    button("theme").click();
    button("theme").outerHTML = '<button aria-label="theme, dark now"></button>';

    repeatEarlyClick();

    expect(heard).toEqual(["theme, dark now"]);
  });

  it.each([
    ["is made on a new language button that offers the same language", "cs", ["language"]],
    ["is dropped when the language button offers the other language by now", "en", []],
  ])("%s", (_what, offered, answered) => {
    button("language").dataset.language = "cs";
    keepOnlyServerClicks(document.getElementById("root")!);
    button("language").click();
    button("language").outerHTML = `<button aria-label="language" data-language="${offered}"></button>`;

    repeatEarlyClick();

    expect(heard).toEqual(answered);
  });

  it("is dropped when the new page has other buttons", () => {
    keepOnlyServerClicks(document.getElementById("root")!);
    button("theme").click();
    button("theme").remove();

    repeatEarlyClick();

    expect(heard).toEqual([]);
  });

  it("does not hold a link, or a button outside the app", () => {
    const outside = vi.fn();
    button("outside").addEventListener("click", outside);

    button("outside").click();
    document.querySelector("a")!.click();

    expect(outside).toHaveBeenCalledOnce();
    expect(heard).toEqual(["link"]);
  });

  it("does not hold a button that the app has drawn itself", () => {
    const root = document.getElementById("root")!;
    keepOnlyServerClicks(root);
    root.insertAdjacentHTML("beforeend", '<button aria-label="reload"></button>');

    button("reload").click();
    button("theme").click();
    expect(heard).toEqual(["reload"]);

    repeatEarlyClick();
    expect(heard).toEqual(["reload", "theme"]);
  });

  it("lets every click through afterwards", () => {
    repeatEarlyClick();

    button("theme").click();

    expect(heard).toEqual(["theme"]);
  });
});

it("asks nothing of a page without the script", () => {
  expect(window.earlyClick).toBeUndefined();

  keepOnlyServerClicks(document.body);
  repeatEarlyClick();

  expect(window.earlyClick).toBeUndefined();
});
