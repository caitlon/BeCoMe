import * as React from "react";
import * as AlertDialogPrimitive from "@radix-ui/react-alert-dialog";
import { X } from "lucide-react";
import { useTranslation } from "react-i18next";

import {
  DIALOG_CLOSE_CLASS,
  DIALOG_CONTENT_CLASS,
  DIALOG_DESCRIPTION_CLASS,
  DIALOG_OVERLAY_CLASS,
  DIALOG_TITLE_CLASS,
} from "@/components/ui/dialog-classes";
import { useReturnFocus } from "@/hooks/use-return-focus";
import { cn } from "@/lib/utils";

const AlertDialog = AlertDialogPrimitive.Root;

const AlertDialogCancel = AlertDialogPrimitive.Cancel;

interface AlertDialogContentProps extends React.ComponentProps<typeof AlertDialogPrimitive.Content> {
  /** Turns the cross off, for a question that has to stay open until its request is answered. */
  readonly closeDisabled?: boolean;
}

function AlertDialogContent({
  className,
  children,
  closeDisabled,
  onOpenAutoFocus,
  onCloseAutoFocus,
  ...props
}: AlertDialogContentProps) {
  const { t } = useTranslation();
  const returnFocus = useReturnFocus({ onOpenAutoFocus, onCloseAutoFocus });

  return (
    <AlertDialogPrimitive.Portal>
      <AlertDialogPrimitive.Overlay className={DIALOG_OVERLAY_CLASS} />
      <AlertDialogPrimitive.Content
        className={cn(DIALOG_CONTENT_CLASS, className)}
        {...returnFocus}
        {...props}
      >
        {children}
        {/* Not Cancel: Radix gives the opening focus to the Cancel that mounts last. */}
        <AlertDialogPrimitive.Action disabled={closeDisabled} className={DIALOG_CLOSE_CLASS}>
          <X className="icon-sm" />
          <span className="sr-only">{t("a11y.close")}</span>
        </AlertDialogPrimitive.Action>
      </AlertDialogPrimitive.Content>
    </AlertDialogPrimitive.Portal>
  );
}

function AlertDialogTitle({ className, ...props }: React.ComponentProps<typeof AlertDialogPrimitive.Title>) {
  return <AlertDialogPrimitive.Title className={cn(DIALOG_TITLE_CLASS, className)} {...props} />;
}

function AlertDialogDescription({
  className,
  ...props
}: React.ComponentProps<typeof AlertDialogPrimitive.Description>) {
  return <AlertDialogPrimitive.Description className={cn(DIALOG_DESCRIPTION_CLASS, className)} {...props} />;
}

export { AlertDialog, AlertDialogContent, AlertDialogTitle, AlertDialogDescription, AlertDialogCancel };
