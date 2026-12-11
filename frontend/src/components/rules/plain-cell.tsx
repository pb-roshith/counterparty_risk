/** Plain wrapped text for every cell: the editor's default cell treats the text as an expression and underlines names it cannot parse in red. */
export const plainCell = ({ value }: { value: string }) => (
  <div className="whitespace-pre-wrap [overflow-wrap:anywhere] px-2 py-1 text-sm">{value}</div>
);
