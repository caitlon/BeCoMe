import * as React from "react";
import { flushSync } from "react-dom";
import * as AccordionPrimitive from "@radix-ui/react-accordion";
import { ChevronDown } from "lucide-react";

import { cn } from "@/lib/utils";

/** The open item: "" when all are closed, null before a person or the browser has opened one. */
const OpenItemContext = React.createContext<[string | null, React.Dispatch<React.SetStateAction<string | null>>]>([
  null,
  () => {},
]);
const ItemValueContext = React.createContext("");

type AccordionProps = Omit<
  AccordionPrimitive.AccordionSingleProps,
  "type" | "collapsible" | "value" | "defaultValue" | "onValueChange"
>;

function Accordion(props: AccordionProps) {
  const openItem = React.useState<string | null>(null);

  return (
    <OpenItemContext.Provider value={openItem}>
      <AccordionPrimitive.Root
        data-accordion=""
        type="single"
        collapsible
        value={openItem[0] ?? ""}
        onValueChange={openItem[1]}
        {...props}
      />
    </OpenItemContext.Provider>
  );
}

function AccordionItem({ className, value, ...props }: React.ComponentProps<typeof AccordionPrimitive.Item>) {
  return (
    <ItemValueContext.Provider value={value}>
      <AccordionPrimitive.Item className={cn("border-b", className)} value={value} {...props} />
    </ItemValueContext.Provider>
  );
}

function AccordionTrigger({ className, children, ...props }: React.ComponentProps<typeof AccordionPrimitive.Trigger>) {
  return (
    <AccordionPrimitive.Header className="flex">
      {/*
        Not transition-all: Firefox looks for a linked text while the page is still taking its styles,
        and questions that change size after that leave the found answer outside the window.
      */}
      <AccordionPrimitive.Trigger
        className={cn(
          "flex flex-1 items-center justify-between py-4 font-medium transition-colors hover:underline [&[data-state=open]>svg]:rotate-180",
          className,
        )}
        {...props}
      >
        {children}
        <ChevronDown className="icon-sm shrink-0 transition-transform duration-200" />
      </AccordionPrimitive.Trigger>
    </AccordionPrimitive.Header>
  );
}

/**
 * The text stays in the page while its item is closed, so that search engines, the browser's find
 * in page and a reader without JavaScript have it.
 */
function AccordionContent({ className, children, ...props }: React.ComponentProps<typeof AccordionPrimitive.Content>) {
  const [openValue, setOpenValue] = React.useContext(OpenItemContext);
  const value = React.useContext(ItemValueContext);
  const open = openValue === value;
  const box = React.useRef<HTMLDivElement>(null);

  // React writes any true `hidden` as hidden="", which keeps the text from find in page. So the
  // attribute is set here, and scripts/prerender.mjs writes it into the HTML in place of the marker.
  React.useLayoutEffect(() => {
    const node = box.current;
    if (!node) return;
    if (open) node.removeAttribute("hidden");
    // Only a box of the prerendered HTML has neither: the browser opened it before the app was there.
    else if (openValue === null && !node.hasAttribute("hidden") && !node.hasAttribute("data-until-found")) {
      // The browser can have opened two of them, and it goes to the first.
      setOpenValue((current) => current ?? value);
    } else node.setAttribute("hidden", "until-found");
  }, [open, openValue, value, setOpenValue]);

  // React has no onBeforeMatch. A layout effect, so that no search can come between the check above
  // and the listener.
  React.useLayoutEffect(() => {
    const node = box.current;
    // The browser scrolls to the match as soon as the event returns: by then this answer has to be
    // there and the one that closes has to be gone.
    const reveal = () => {
      flushSync(() => setOpenValue(value));
      node?.closest("[data-accordion]")?.getAnimations({ subtree: true }).forEach((slide) => slide.finish());
    };
    node?.addEventListener("beforematch", reveal);
    return () => node?.removeEventListener("beforematch", reveal);
  }, [value, setOpenValue]);

  return (
    // Radix measures this element with its transitions switched off, so the slide is on the ones inside.
    <AccordionPrimitive.Content
      forceMount
      {...props}
      {...(!open && { role: undefined, "aria-labelledby": undefined })}
    >
      <div
        className={cn(
          "grid text-sm transition-[grid-template-rows] duration-200 ease-[ease-out] noscript:grid-rows-[1fr]",
          // The row of a box that the browser has opened by itself takes its height without the app.
          open ? "grid-rows-[1fr]" : "grid-rows-[0fr] has-[>:not([hidden])]:grid-rows-[1fr]",
        )}
      >
        <div
          ref={box}
          data-until-found=""
          className={cn(
            // Without JavaScript the answer shows, also where the browser knows no "until-found".
            "overflow-hidden noscript:block noscript:[content-visibility:visible]",
            // Only once something was opened: from the start it would hold the text of a box that the app
            // draws in the accessibility tree while its first `hidden` arrives.
            openValue !== null && "transition-[content-visibility] transition-discrete duration-200",
          )}
        >
          <div className={cn("pb-4 pt-0", className)}>{children}</div>
        </div>
      </div>
    </AccordionPrimitive.Content>
  );
}

export { Accordion, AccordionItem, AccordionTrigger, AccordionContent };
