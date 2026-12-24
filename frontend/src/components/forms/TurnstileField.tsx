import * as React from "react";
import { useTranslation } from "react-i18next";

import { useTheme } from "@/components/ThemeProvider";
import { TurnstileUnfinishedError } from "@/lib/errors";
import {
  getTurnstileSiteKey,
  loadTurnstileScript,
  TurnstileAction,
  TurnstileApi,
} from "@/lib/turnstile";
import { cn } from "@/lib/utils";

/** How long a press waits for the widget's token before it gives up. */
const TOKEN_WAIT_MS = 15_000;

interface TokenWait {
  readonly resolve: (token: string) => void;
  readonly reject: (error: TurnstileUnfinishedError) => void;
  readonly timer: number;
}

/** What a form holding this widget can ask it to do. */
export interface TurnstileFieldHandle {
  /**
   * Hands over the token for one request and lets go of it, so it never goes out twice.
   *
   * Resolves at once with null when the build has no sitekey, and with the held token
   * when there is one. Otherwise it waits for the next token the widget mints, through
   * a rebuild of the widget if the theme or the language changes meanwhile, and rejects
   * with TurnstileUnfinishedError when that takes too long ("late") or the widget fails
   * ("failed"). A call after a failure starts the check over, loading the script again
   * if no widget was drawn.
   *
   * The promise can also never settle: when a newer call takes the wait over, and when
   * the field is unmounted. The caller's request then never starts, and no message
   * turns up on whatever page comes next.
   */
  takeToken(): Promise<string | null>;
  /**
   * Starts a fresh challenge if a token of the current one has been taken.
   *
   * A token is spent by the request that carried it, so a form calls this after an
   * attempt. With no token taken there is nothing to replace, and restarting would
   * throw away a check the person may be in the middle of.
   */
  reset(): void;
}

interface TurnstileFieldProps {
  /** Which form this is, so the token it mints only opens that form's endpoint. */
  readonly action: TurnstileAction;
  readonly className?: string;
}

/**
 * The Cloudflare Turnstile widget for the four auth forms open to anonymous callers.
 *
 * Renders nothing at all when the build has no sitekey, which is how local development
 * and the test suites keep working: `takeToken()` then answers null at once.
 *
 * The widget is drawn by an effect rather than by markup because Cloudflare's script is
 * loaded in explicit mode and the container has to exist first. Theme and language are
 * fixed at render time by Cloudflare, so changing either rebuilds the widget: the effect
 * drops the token on the way out and the new widget mints another.
 */
const TurnstileField = React.forwardRef<TurnstileFieldHandle, TurnstileFieldProps>(
  ({ action, className }, ref) => {
    const { t, i18n } = useTranslation("auth");
    const { resolvedTheme } = useTheme();
    const siteKey = getTurnstileSiteKey();
    const language = i18n.resolvedLanguage ?? "auto";

    const containerRef = React.useRef<HTMLDivElement>(null);
    const widgetRef = React.useRef<{ api: TurnstileApi; id: string } | null>(null);
    const [failed, setFailed] = React.useState(false);
    // The same fact for takeToken(), which can be called before the next render.
    const failedRef = React.useRef(false);
    const tokenRef = React.useRef<string | null>(null);
    const takenRef = React.useRef(false);
    const waitRef = React.useRef<TokenWait | null>(null);
    // Raised to run the drawing effect again when there is no widget to restart.
    const [attempt, setAttempt] = React.useState(0);

    const markFailed = React.useCallback((value: boolean) => {
      failedRef.current = value;
      setFailed(value);
    }, []);

    /** Takes the pending wait, if any, off the field; settling it is up to the caller. */
    const endWait = React.useCallback(() => {
      const wait = waitRef.current;
      waitRef.current = null;
      window.clearTimeout(wait?.timer);
      return wait;
    }, []);

    const fail = React.useCallback(() => {
      markFailed(true);
      tokenRef.current = null;
      endWait()?.reject(new TurnstileUnfinishedError("failed"));
    }, [markFailed, endWait]);

    // Also the widget's own expiry callback: an expired token is replaced, taken or not.
    const restartWidget = React.useCallback(() => {
      tokenRef.current = null;
      takenRef.current = false;
      const widget = widgetRef.current;
      if (widget) {
        widget.api.reset(widget.id);
      }
    }, []);

    React.useImperativeHandle(
      ref,
      () => ({
        takeToken() {
          if (siteKey === "") {
            return Promise.resolve(null);
          }
          endWait();
          const held = tokenRef.current;
          if (held !== null) {
            tokenRef.current = null;
            takenRef.current = true;
            return Promise.resolve(held);
          }
          // A challenge that failed, or whose token is already gone, mints no other by itself.
          if (failedRef.current || takenRef.current) {
            if (widgetRef.current === null) {
              setAttempt((count) => count + 1);
            }
            markFailed(false);
            restartWidget();
          }
          return new Promise<string>((resolve, reject) => {
            const timer = window.setTimeout(
              () => endWait()?.reject(new TurnstileUnfinishedError("late")),
              TOKEN_WAIT_MS
            );
            waitRef.current = { resolve, reject, timer };
          });
        },
        reset() {
          if (takenRef.current) {
            restartWidget();
          }
        },
      }),
      [siteKey, endWait, markFailed, restartWidget]
    );

    // Only the field leaving drops a wait: a rebuild of the widget below keeps it.
    React.useEffect(
      () => () => {
        endWait();
      },
      [endWait]
    );

    React.useEffect(() => {
      if (siteKey === "") {
        return;
      }
      const container = containerRef.current;
      /* v8 ignore next 3 -- the container is in the DOM before any effect runs */
      if (container === null) {
        return;
      }

      // This effect runs again whenever the widget has to be rebuilt (theme, language,
      // action, sitekey, a new attempt), and the new widget has not failed at anything yet.
      markFailed(false);

      let active = true;

      loadTurnstileScript()
        .then((api) => {
          // The form was closed while the script was in flight; drawing a widget into a
          // detached node would leave Cloudflare holding it for the life of the page.
          if (!active) {
            return;
          }
          const id = api.render(container, {
            sitekey: siteKey,
            action,
            theme: resolvedTheme,
            language,
            callback: (token) => {
              markFailed(false);
              const wait = endWait();
              takenRef.current = wait !== null;
              if (wait) {
                wait.resolve(token);
              } else {
                tokenRef.current = token;
              }
            },
            "error-callback": fail,
            // Five minutes have passed with the form still open.
            "expired-callback": restartWidget,
          });
          if (id === undefined) {
            fail();
            return;
          }
          widgetRef.current = { api, id };
        })
        .catch(fail);

      return () => {
        active = false;
        const widget = widgetRef.current;
        widgetRef.current = null;
        tokenRef.current = null;
        takenRef.current = false;
        if (widget) {
          widget.api.remove(widget.id);
        }
      };
    }, [siteKey, action, resolvedTheme, language, attempt, markFailed, endWait, fail, restartWidget]);

    if (siteKey === "") {
      return null;
    }

    return (
      <div className={cn("space-y-2", className)}>
        <div ref={containerRef} />
        {failed && (
          <p role="alert" className="text-sm text-destructive">
            {t("turnstile.error")}
          </p>
        )}
      </div>
    );
  }
);
TurnstileField.displayName = "TurnstileField";

export { TurnstileField };
