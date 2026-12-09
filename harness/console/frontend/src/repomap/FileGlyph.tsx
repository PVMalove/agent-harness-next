/* The row glyphs of the Repo Map lists: code (`</>`) or a page for a document. Decorative. */
export function FileGlyph({ doc }: { doc: boolean }) {
  return doc ? (
    <svg className="ds-rm-glyph" viewBox="0 0 24 24" aria-hidden="true"><path d="M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8z" /><path d="M14 3v5h5" /><path d="M9 13h6M9 17h4" /></svg>
  ) : (
    <svg className="ds-rm-glyph" viewBox="0 0 24 24" aria-hidden="true"><path d="m8 7-5 5 5 5" /><path d="m16 7 5 5-5 5" /></svg>
  );
}
