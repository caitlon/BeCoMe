// Every English text, for the prerender and the tests. A page imports only its own.
import.meta.glob(["./*.ts", "!./all.ts"], { eager: true });
