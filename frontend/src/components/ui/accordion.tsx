import * as React from "react";
import { flushSync } from "react-dom";
import * as AccordionPrimitive from "@radix-ui/react-accordion";
import { ChevronDown } from "lucide-react";

import { cn } from "@/lib/utils";

const OpenItemContext = React.createContext<[string, (value: string) => void]>(["", () => {}]);
const ItemValueContext = React.createContext("");

type AccordionProps = Omit<
  AccordionPrimitive.AccordionSingleProps,
  "type" | "collapsible" | "value" | "defaultValue" | "onValueChange"
>;

function Accordion(props: AccordionProps) {
  const openItem = React.useState("");

  return (
    <OpenItemContext.Provider value={openItem}>
      <AccordionPrimitive.Root
        data-accordion=""
        type="single"
        collapsible
        value={openItem[0]}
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
      <AccordionPrimitive.Trigger
        className={cn(
          "flex flex-1 items-center justify-between py-4 font-medium transition-all hover:underline [&[data-state=open]>svg]:rotate-180",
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

  // React writes any true `hidden` as hidden="", which keeps the text from find in page.
  React.useLayoutEffect(() => {
    if (open) box.current?.removeAttribute("hidden");
    else box.current?.setAttribute("hidden", "until-found");
  }, [open]);

  // React has no onBeforeMatch.
  React.useEffect(() => {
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
          open ? "grid-rows-[1fr]" : "grid-rows-[0fr]",
        )}
      >
        {/*
          Before the app is there, visibility alone hides a closed answer. Chromium 161 never searches
          hidden="until-found" content that CSS content-visibility already skipped when the attribute came.
        */}
        <div
          ref={box}
          className={cn(
            "overflow-hidden transition-[content-visibility] transition-discrete duration-200",
            !open && "not-[[hidden]]:invisible noscript:not-[[hidden]]:visible",
          )}
        >
          <div className={cn("pb-4 pt-0", className)}>{children}</div>
        </div>
      </div>
    </AccordionPrimitive.Content>
  );
}

export { Accordion, AccordionItem, AccordionTrigger, AccordionContent };
