import {
  Children,
  createContext,
  isValidElement,
  startTransition,
  useContext,
  useMemo,
  useState,
  type ComponentProps,
  type ReactNode,
} from "react";
import {
  AnimatePresence as FramerPresence,
  LazyMotion,
  MotionConfig,
  PresenceContext,
  type AnimatePresenceProps,
} from "framer-motion";

const FeaturesLoaded = createContext(false);

/**
 * Whether the part of framer-motion that moves things has loaded. Until then, and for good when it
 * does not load, an animated element is a plain one.
 */
// eslint-disable-next-line react-refresh/only-export-components -- the hook of the provider below
export function useMotionLoaded(): boolean {
  return useContext(FeaturesLoaded);
}

/**
 * Gives the app framer-motion in its light form: `m` elements, whose animations are a chunk of their
 * own. A page does not wait for that chunk, see `Entrances`. The full `motion` element would bring it
 * back into the start; eslint and `strict` refuse it.
 */
export function Motion({ children }: { readonly children: ReactNode }) {
  const [loaded, setLoaded] = useState(false);

  const loadFeatures = async () => {
    const { default: features } = await import("@/lib/motion-features");
    // After LazyMotion has them, so that what is on the screen takes them up at rest. A transition, as
    // in LazyMotion itself: React may finish hydrating the page first.
    setTimeout(() => startTransition(() => setLoaded(true)));
    return features;
  };

  return (
    <LazyMotion features={loadFeatures} strict>
      <MotionConfig reducedMotion="user">
        <FeaturesLoaded value={loaded}>
          <Entrances>{children}</Entrances>
        </FeaturesLoaded>
      </MotionConfig>
    </LazyMotion>
  );
}

type Presence = NonNullable<ComponentProps<typeof PresenceContext.Provider>["value"]>;

/** What framer-motion gives an element under `<AnimatePresence>`: its entrance plays. */
const ENTERING: Presence = { id: "page", isPresent: true, register: () => () => {} };

interface EntrancesProps {
  /** Keeps the elements where their entrance ends, whether or not they could play it. */
  readonly atRest?: boolean;
  readonly children: ReactNode;
}

/**
 * Lets the elements below play their entrance animation, once the animations have loaded. Before that
 * an element starts where its entrance ends: at opacity 0 it would wait for a file that may not come.
 */
export function Entrances({ atRest = false, children }: EntrancesProps) {
  const outer = useContext(PresenceContext) ?? ENTERING;
  const still = !useMotionLoaded() || atRest;
  // What `initial={false}` of framer-motion's own `<AnimatePresence>` gives the elements below. That
  // component would keep it for every later element too.
  const presence = useMemo(() => (still ? { ...outer, initial: false as const } : outer), [outer, still]);
  return <PresenceContext value={presence}>{children}</PresenceContext>;
}

/** framer-motion's `<AnimatePresence>`, whose children enter by the rule of `Entrances`. */
export function AnimatePresence({ children, ...props }: AnimatePresenceProps & { readonly children?: ReactNode }) {
  return (
    <FramerPresence {...props}>
      {Children.map(children, (child) => isValidElement(child) && <Entrances key={child.key}>{child}</Entrances>)}
    </FramerPresence>
  );
}
