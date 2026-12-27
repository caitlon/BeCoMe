import * as React from "react";

import { useScrollsSideways } from "@/hooks/use-scrolls-sideways";
import { cn } from "@/lib/utils";

const CaptionId = React.createContext<string | undefined>(undefined);

/** Named by its TableCaption or by `aria-labelledby`. */
function Table({ className, "aria-labelledby": labelledBy, ...props }: React.ComponentProps<"table">) {
  const captionId = React.useId();
  const [frame, scrolls] = useScrollsSideways<HTMLDivElement>();
  // A Tab stop only while there is something to scroll to, or while it has the focus.
  const scrollArea = scrolls
    ? { role: "region", tabIndex: 0, "aria-labelledby": labelledBy ?? captionId }
    : undefined;

  return (
    <CaptionId value={captionId}>
      <div
        ref={frame}
        className="relative w-full overflow-auto focus-visible:rounded-sm focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
        {...scrollArea}
      >
        <table
          className={cn("w-full caption-bottom text-sm", className)}
          aria-labelledby={labelledBy}
          {...props}
        />
      </div>
    </CaptionId>
  );
}

function TableHeader({ className, ...props }: React.ComponentProps<"thead">) {
  return <thead className={cn("[&_tr]:border-b", className)} {...props} />;
}

function TableBody({ className, ...props }: React.ComponentProps<"tbody">) {
  return <tbody className={cn("[&_tr:last-child]:border-0", className)} {...props} />;
}

function TableRow({ className, ...props }: React.ComponentProps<"tr">) {
  return (
    <tr
      className={cn("border-b transition-colors data-[state=selected]:bg-muted hover:bg-muted/50", className)}
      {...props}
    />
  );
}

function TableHead({ className, scope = "col", ...props }: React.ComponentProps<"th">) {
  return (
    <th
      scope={scope}
      className={cn(
        "h-12 px-4 text-left align-middle font-medium text-muted-foreground [&:has([role=checkbox])]:pr-0",
        className,
      )}
      {...props}
    />
  );
}

/** The cell that names its row, with the look of the cells beside it. */
function TableRowHeader({ className, ...props }: React.ComponentProps<"th">) {
  return (
    <th
      scope="row"
      className={cn("p-4 text-left align-middle font-normal [&:has([role=checkbox])]:pr-0", className)}
      {...props}
    />
  );
}

function TableCell({ className, ...props }: React.ComponentProps<"td">) {
  return <td className={cn("p-4 align-middle [&:has([role=checkbox])]:pr-0", className)} {...props} />;
}

function TableCaption({ className, ...props }: React.ComponentProps<"caption">) {
  const id = React.use(CaptionId);
  return <caption id={id} className={cn("mt-4 text-sm text-muted-foreground", className)} {...props} />;
}

export { Table, TableHeader, TableBody, TableHead, TableRow, TableRowHeader, TableCell, TableCaption };
