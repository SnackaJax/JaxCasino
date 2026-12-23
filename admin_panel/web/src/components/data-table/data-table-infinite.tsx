"use client";

import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/custom/table";
import { DataTableFilterControls } from "@/components/data-table/data-table-filter-controls";
import { DataTableFilterRail } from "@/components/data-table/data-table-filter-rail";
import { DataTableProvider } from "@/components/data-table/data-table-provider";
import { DataTableResetButton } from "@/components/data-table/data-table-reset-button";
import { DataTableToolbar } from "@/components/data-table/data-table-toolbar"; // TODO: check where to put this
import type { DataTableFilterField } from "@/components/data-table/types";
import { Button } from "@/components/ui/button";
import { useHotKey } from "@/hooks/use-hot-key";
import { useMediaQuery } from "@/hooks/use-media-query";
import { useLocalStorage } from "@/hooks/use-local-storage";
import {
  getColumnOrderKey,
  getColumnVisibilityKey,
} from "@/lib/constants/local-storage";
import { formatCompactNumber } from "@/lib/format";
import { useFilterActions } from "@/lib/store/hooks/useFilterActions";
import { useFilterState } from "@/lib/store/hooks/useFilterState";
import {
  dataTableFeatures,
  type DataTableFeatures,
} from "@/lib/table/features";
import { cn } from "@/lib/utils";
import { useControls } from "@/providers/controls";
import {
  type FetchNextPageOptions,
  type FetchPreviousPageOptions,
} from "@tanstack/react-query";
import type {
  ColumnDef,
  ColumnFiltersState,
  ColumnVisibilityState,
  Row,
  RowData,
  RowSelectionState,
  SortingState,
  TableOptions,
  Table as TTable,
} from "@tanstack/react-table";
import { flexRender, Subscribe, useTable } from "@tanstack/react-table";
import { LoaderCircle } from "lucide-react";
import * as React from "react";
import { canLoadMore, columnSizeStyle } from "./utils";

// TODO: add a possible chartGroupBy
/**
 * BREAKING (v9): the `TValue` type parameter is gone.
 *
 * It forced every column in the array to share one cell-value type, which was
 * never true. v9 makes per-column `TValue` explicit (`ColumnDef<TFeatures,
 * TData, TValue>`, and `columnHelper.columns([...])` to preserve it), and the
 * `columns` table option is typed against the default `CellData`. Every call
 * site in this repo passed `unknown` anyway.
 */
export interface DataTableInfiniteProps<TData extends RowData> {
  columns: ColumnDef<DataTableFeatures, TData>[];
  /**
   * Extra classes for each row, re-evaluated whenever this callback's identity
   * changes — that is how live mode dims the rows behind it.
   *
   * Keep it stable (the React Compiler, or a `useCallback`): it is compared by
   * the row memo, so a fresh arrow per render re-renders every row on screen.
   */
  getRowClassName?: (row: Row<DataTableFeatures, TData>) => string;
  // REMINDER: make sure to pass the correct id to access the rows
  getRowId?: TableOptions<DataTableFeatures, TData>["getRowId"];
  data: TData[];
  defaultColumnFilters?: ColumnFiltersState;
  defaultColumnSorting?: SortingState;
  defaultRowSelection?: RowSelectionState;
  defaultColumnVisibility?: ColumnVisibilityState;
  filterFields?: DataTableFilterField<TData>[];
  // REMINDER: close to the same signature as the `facetedUniqueValues` slot on
  // `tableFeatures()`, but resolved rather than curried
  getFacetedUniqueValues?: (
    table: TTable<DataTableFeatures, TData>,
    columnId: string,
  ) => Map<string, number>;
  getFacetedMinMaxValues?: (
    table: TTable<DataTableFeatures, TData>,
    columnId: string,
  ) => undefined | [number, number];
  totalRows?: number;
  /**
   * How many rows match the active filters, as reported by the server.
   *
   * Must be authoritative relative to what `fetchNextPage` can actually return:
   * both the "Load More" button (`canLoadMore`) and the scroll auto-load stop
   * once `totalRowsFetched` reaches it. A value that under-reports the real
   * count makes the remaining rows unreachable, because there is no other way
   * to trigger a fetch. Leave it undefined rather than pass a guess — the
   * button then falls back to `hasNextPage` alone.
   */
  filterRows?: number;
  totalRowsFetched?: number;
  isFetching?: boolean;
  isLoading?: boolean;
  hasNextPage?: boolean;
  /**
   * Fetch the next page while scrolling, a few screens before the last loaded row, so the list never seems to end.
   * The "Load More" button stays for lists too short to scroll (a filter that matches few of the loaded rows).
   */
  autoLoad?: boolean;
  fetchNextPage: (
    options?: FetchNextPageOptions | undefined,
  ) => Promise<unknown>;
  fetchPreviousPage?: (
    options?: FetchPreviousPageOptions | undefined,
  ) => Promise<unknown>;
  renderLiveRow?: (props?: {
    row: Row<DataTableFeatures, TData>;
  }) => React.ReactNode;
  // Used to store column order and visibility in local storage for specific data-table namespace
  tableId?: string;
  // Optional slots for extensibility
  commandSlot?: React.ReactNode;
  sheetSlot?: React.ReactNode;
  toolbarActions?: React.ReactNode;
  chartSlot?: React.ReactNode;
  footerSlot?: React.ReactNode;
  floatingBarSlot?: React.ReactNode;
  className?: string;
  /**
   * On a phone (narrower than 768px) the rows are drawn as cards with this instead of as a table; tapping a card
   * opens it like clicking a row. A "sort by" picker stands in for the column headers.
   */
  renderCard?: (row: Row<DataTableFeatures, TData>) => React.ReactNode;
}

/** Less than four screens left below: far enough ahead that the next rows are there before you are. */
const nearEnd = (el: HTMLElement) =>
  el.scrollHeight - el.scrollTop - el.clientHeight < 4 * el.clientHeight;

export function DataTableInfinite<TData extends RowData>({
  columns,
  getRowClassName,
  getRowId,
  data,
  defaultColumnFilters = [],
  defaultColumnSorting = [],
  defaultRowSelection = {},
  defaultColumnVisibility = {},
  filterFields = [],
  isFetching,
  isLoading,
  fetchNextPage,
  hasNextPage,
  autoLoad = false,
  fetchPreviousPage,
  totalRows,
  filterRows,
  totalRowsFetched = 0,
  getFacetedUniqueValues,
  getFacetedMinMaxValues,
  renderLiveRow,
  tableId = "infinite",
  commandSlot,
  sheetSlot,
  toolbarActions,
  chartSlot,
  footerSlot,
  floatingBarSlot,
  className,
  renderCard,
}: DataTableInfiniteProps<TData>) {
  const phone = useMediaQuery("(max-width: 767px)");
  const cards = !!renderCard && phone;
  const [columnFilters, setColumnFilters] =
    React.useState<ColumnFiltersState>(defaultColumnFilters);
  const [sorting, setSorting] =
    React.useState<SortingState>(defaultColumnSorting);
  const [rowSelection, setRowSelection] =
    React.useState<RowSelectionState>(defaultRowSelection);
  const [columnOrder, setColumnOrder] = useLocalStorage<string[]>(
    getColumnOrderKey(tableId),
    [],
  );
  const [columnVisibility, setColumnVisibility] =
    useLocalStorage<ColumnVisibilityState>(
      getColumnVisibilityKey(tableId),
      defaultColumnVisibility,
    );
  // column widths dragged by the user, remembered per table like the order and visibility
  const [columnSizing, setColumnSizing] = useLocalStorage<Record<string, number>>(
    `${getColumnOrderKey(tableId)}-sizing`,
    {},
  );
  const tableRef = React.useRef<HTMLTableElement>(null);

  // Detect if a select column exists to enable multi-row selection
  const hasSelectColumn = React.useMemo(
    () => columns.some((col) => col.meta?.kind === "select"),
    [columns],
  );

  // the element that scrolls (table or cards), and pages fetched since the last scroll (see the effect below)
  const scrollerRef = React.useRef<HTMLElement | null>(null);
  const unscrolledRef = React.useRef(0);

  const onScroll = React.useCallback(
    (e: React.UIEvent<HTMLElement>) => {
      if (autoLoad) {
        scrollerRef.current = e.currentTarget;
        unscrolledRef.current = 0;
        if (hasNextPage && !isFetching && nearEnd(e.currentTarget)) fetchNextPage();
        return;
      }
      const onPageBottom =
        Math.ceil(e.currentTarget.scrollTop + e.currentTarget.clientHeight) >=
        e.currentTarget.scrollHeight;

      if (onPageBottom && !isFetching && totalRowsFetched < (filterRows ?? 0)) {
        fetchNextPage();
      }
    },
    [autoLoad, hasNextPage, fetchNextPage, isFetching, filterRows, totalRowsFetched],
  );

  // Someone who scrolled to the very end while a page was loading doesn't scroll again, so look once more when it's in.
  // With a filter on, a page may add few rows or none: stop after a few until they scroll again.
  React.useEffect(() => {
    const el = scrollerRef.current;
    if (!autoLoad || !el?.isConnected || !hasNextPage || isFetching) return;
    if (el.scrollTop > 0 && nearEnd(el) && unscrolledRef.current < 5) {
      unscrolledRef.current += 1;
      fetchNextPage();
    }
  }, [autoLoad, hasNextPage, isFetching, fetchNextPage, totalRowsFetched]);

  // See `canLoadMore` — `hasNextPage` stays true past the final row because the
  // API only signals the end with an empty page.
  const hasMoreToLoad = canLoadMore({
    hasNextPage,
    filterRows,
    totalRowsFetched,
  });

  /**
   * BREAKING (v9): the options object has to be memoized by the caller.
   *
   * `useTable` ends with `useMemo(() => ({ ...table, options, state }), [table,
   * options, state])`, so an inline literal hands back a *new* table object on
   * every render — v8's `useReactTable` returned one stable instance. That
   * identity is what `DataTableProvider` memoizes its context value on, so an
   * unmemoized literal re-renders every `useDataTable()` consumer (toolbar,
   * filter controls, command, sheet, floating bar) and re-runs the
   * `useReactTableSync` effect on each ResizeObserver tick, `isFetching` flip
   * and live poll.
   */
  const tableOptions = React.useMemo(
    () => ({
      // Row models, filter fns and sort fns all live on the feature set in v9 —
      // see `lib/table/features.ts`.
      features: dataTableFeatures,
      // This table paginates on the server (cursor-based, via `fetchNextPage`),
      // so client pagination must be off. It is not optional: the shared feature
      // set registers `paginatedRowModel` for the paginated blocks, and v9
      // routes `getRowModel()` through it whenever that slot exists and this
      // flag is falsy — silently truncating every page to the default pageSize
      // of 10.
      manualPagination: true,
      data,
      columns,
      state: {
        columnFilters,
        sorting,
        columnVisibility,
        rowSelection,
        columnOrder,
        columnSizing,
      },
      onColumnSizingChange: setColumnSizing,
      enableMultiRowSelection: hasSelectColumn,
      columnResizeMode: "onChange" as const,
      getRowId,
      onColumnVisibilityChange: setColumnVisibility,
      onColumnFiltersChange: setColumnFilters,
      onRowSelectionChange: setRowSelection,
      onSortingChange: setSorting,
      onColumnOrderChange: setColumnOrder,
      debugAll: false,
      // Kept on `meta` for consumers that declared it in `react-table.d.ts`;
      // `Row` reads the prop, not this — see the reminder on that prop.
      meta: { getRowClassName },
    }),
    [
      data,
      columns,
      columnFilters,
      sorting,
      columnVisibility,
      rowSelection,
      columnOrder,
      hasSelectColumn,
      getRowId,
      setColumnVisibility,
      setColumnFilters,
      setRowSelection,
      setSorting,
      setColumnOrder,
      getRowClassName,
    ],
  );

  const table = useTable(tableOptions);

  // Clear multi-select when filters or sorting change
  React.useEffect(() => {
    if (hasSelectColumn) {
      setRowSelection({});
    }
  }, [columnFilters, sorting, hasSelectColumn, setRowSelection]);

  // NOTE: Filter, sort, and selection syncing is now handled by DataTableStoreSync

  /**
   * https://tanstack.com/table/latest/docs/guide/column-sizing#advanced-column-resizing-performance
   * Instead of calling `column.getSize()` on every render for every header
   * and especially every data cell (very expensive),
   * we will calculate all column sizes at once at the root table level in a useMemo
   * and pass the column sizes down as CSS variables to the <table> element.
   */
  const columnSizeVars = React.useMemo(() => {
    const headers = table.getFlatHeaders();
    const colSizes: { [key: string]: string } = {};
    for (let i = 0; i < headers.length; i++) {
      const header = headers[i]!;
      // REMINDER: replace "." with "-" to avoid invalid CSS variable name (e.g. "timing.dns" -> "timing-dns")
      // the remembered widths (columnSizing) reach the table's own state a render later, so read them directly
      const def = header.column.columnDef;
      const saved = columnSizing[header.column.id];
      const size =
        saved === undefined
          ? header.column.getSize()
          : Math.min(def.maxSize ?? Infinity, Math.max(def.minSize ?? 20, saved));
      colSizes[`--header-${header.id.replaceAll(".", "-")}-size`] = `${size}px`;
      colSizes[`--col-${header.column.id.replaceAll(".", "-")}-size`] = `${size}px`;
    }
    return colSizes;
  }, [
    table.state.columnResizing,
    table.state.columnSizing,
    table.state.columnVisibility,
    // the widths are kept outside the table (remembered in the browser): recompute when they change
    columnSizing,
    columnVisibility,
  ]);

  useHotKey(() => {
    setColumnOrder([]);
    setColumnVisibility(defaultColumnVisibility);
  }, "u");

  const { setFilters } = useFilterActions();

  /**
   * REMINDER: the detail row id is deliberately *not* read here.
   * Subscribing to it at this level re-rendered the entire table on every
   * detail click, and — because the callback closed over it — handed every
   * `MemoizedRow` a new `onRowClick`, so all rows re-rendered too. Each row
   * reads its own detail state instead and passes it back in, which keeps this
   * callback stable across selections.
   */
  const onRowClick = React.useCallback(
    (row: Row<DataTableFeatures, TData>, isDetail: boolean) => {
      if (hasSelectColumn) {
        setFilters({ uuid: isDetail ? null : row.id });
      } else {
        row.toggleSelected();
      }
    },
    [hasSelectColumn, setFilters],
  );

  return (
    <DataTableProvider
      table={table}
      columns={columns}
      filterFields={filterFields}
      columnFilters={columnFilters}
      sorting={sorting}
      rowSelection={rowSelection}
      columnOrder={columnOrder}
      columnVisibility={columnVisibility}
      enableColumnOrdering={true}
      isLoading={isFetching || isLoading}
      totalRows={totalRows}
      // Verbatim, no client-side stand-in: consumers that only display a
      // number fall back themselves (`DataTableToolbar`), and anything that
      // promises it to the server must not be handed the loaded-row count as
      // if it were the match count.
      filterRows={filterRows}
      getFacetedUniqueValues={getFacetedUniqueValues}
      getFacetedMinMaxValues={getFacetedMinMaxValues}
    >
      {/*
        The viewport is the frame: the sidebar and the main column are both
        exactly one screen tall, and the only things that scroll are the filter
        list and the table container. Nothing here depends on a measured
        height, so the page itself can never grow past the viewport.
      */}
      <div
        className={cn(
          "flex h-full w-full flex-col sm:flex-row",
          // Single source of truth for the panel width: the panel, its inner
          // wrapper and the main pane's `max-width` all read this variable so
          // they animate in lockstep.
          "sm:[--controls-width:13rem] md:[--controls-width:18rem]",
        )}
        style={columnSizeVars as React.CSSProperties}
      >
        <FilterPanel>
          <div className="border-border bg-background shrink-0 border-b p-2">
            <div className="flex h-[46px] items-center justify-between gap-3">
              <p className="text-foreground px-2 font-medium">Filters</p>
              <div>
                {table.state.columnFilters.length ? (
                  <DataTableResetButton />
                ) : null}
              </div>
            </div>
          </div>
          {/* REMINDER: no top padding - it would offset the first filter row */}
          <div className="min-h-0 flex-1 px-2 pb-2 sm:overflow-y-scroll">
            <DataTableFilterControls />
          </div>
          {footerSlot ? (
            <div className="border-border bg-background shrink-0 border-t p-4">
              {footerSlot}
            </div>
          ) : null}
        </FilterPanel>
        <div
          className={cn(
            "border-border relative flex h-full max-w-full flex-1 flex-col",
            // Collapsed, the panel is w-0 and the border would sit on the
            // viewport edge. Keep the 1px so nothing shifts, drop the colour.
            "sm:border-l sm:border-l-transparent",
            "sm:group-data-[expanded=true]/controls:border-l-border",
            // Chrome issue
            "sm:group-data-[expanded=true]/controls:max-w-[calc(100%-var(--controls-width))]",
            // Matches the panel's own transition: without it the pane snaps to
            // its final width while the panel is still sliding.
            "transition-[max-width,border-color] duration-200 ease-linear motion-reduce:transition-none",
          )}
        >
          <DataTableFilterRail />
          <div
            className={cn(
              "bg-background flex shrink-0 flex-col gap-4 p-2 pb-4",
              // Above the table so the command palette's popover overlays it.
              "relative z-10",
            )}
          >
            {commandSlot}
            {/* TBD: better flexibility with compound components? */}
            <DataTableToolbar
              renderActions={toolbarActions ? () => toolbarActions : undefined}
            />
            {chartSlot}
          </div>
          {/* `min-h-0` lets the flex item shrink so the table container scrolls instead of the page. */}
          {cards ? (
            <CardList
              table={table}
              renderCard={renderCard!}
              onRowClick={onRowClick}
              onScroll={onScroll}
              more={hasMoreToLoad}
              busy={!!(isFetching || isLoading)}
              fetchNextPage={() => fetchNextPage()}
            />
          ) : (
          <div className="z-0 min-h-0 flex-1">
            <Table
              ref={tableRef}
              onScroll={onScroll}
              // REMINDER: https://stackoverflow.com/questions/50361698/border-style-do-not-work-with-sticky-position-element
              className="border-separate border-spacing-0"
              containerClassName="max-h-full"
            >
              <TableHeader className={cn("bg-background sticky top-0 z-20")}>
                {table.getHeaderGroups().map((headerGroup) => (
                  <TableRow
                    key={headerGroup.id}
                    className={cn(
                      "bg-muted/50 hover:bg-muted/50",
                      "*:border-t [&>:not(:last-child)]:border-r",
                    )}
                  >
                    {headerGroup.headers.map((header) => {
                      return (
                        <TableHead
                          key={header.id}
                          style={columnSizeStyle(
                            header.column,
                            `--header-${header.id.replaceAll(".", "-")}-size`,
                            "min",
                          )}
                          className={cn(
                            "border-border relative truncate border-b select-none last:[&>.cursor-col-resize]:opacity-0",
                            header.column.columnDef.meta?.headerClassName,
                          )}
                          aria-sort={
                            header.column.getIsSorted() === "asc"
                              ? "ascending"
                              : header.column.getIsSorted() === "desc"
                                ? "descending"
                                : "none"
                          }
                        >
                          {header.isPlaceholder
                            ? null
                            : flexRender(
                                header.column.columnDef.header,
                                header.getContext(),
                              )}
                          {header.column.getCanResize() && (
                            <div
                              onDoubleClick={() => header.column.resetSize()}
                              onMouseDown={header.getResizeHandler()}
                              onTouchStart={header.getResizeHandler()}
                              className={cn(
                                "user-select-none absolute top-0 -right-2 z-10 flex h-full w-4 cursor-col-resize touch-none justify-center",
                                "before:bg-border before:absolute before:inset-y-0 before:w-px before:translate-x-px",
                              )}
                            />
                          )}
                        </TableHead>
                      );
                    })}
                  </TableRow>
                ))}
              </TableHeader>
              <TableBody
                id="content"
                tabIndex={-1}
                className="outline-primary outline-1 -outline-offset-1 transition-colors outline-none focus-visible:outline-solid"
                // REMINDER: keeps the first rows out from under the sticky
                // header when "skip to content" focuses the body
                style={{ scrollMarginTop: "40px" }}
              >
                {table.getRowModel().rows?.length ? (
                  table.getRowModel().rows.map((row) => (
                    // REMINDER: if we want to add arrow navigation https://github.com/TanStack/table/discussions/2752#discussioncomment-192558
                    <React.Fragment key={row.id}>
                      {renderLiveRow?.({ row })}
                      <MemoizedRow
                        row={row}
                        selected={row.getIsSelected()}
                        isMultiSelect={hasSelectColumn}
                        onRowClick={onRowClick}
                        getRowClassName={getRowClassName}
                      />
                    </React.Fragment>
                  ))
                ) : (
                  <React.Fragment>
                    {renderLiveRow?.()}
                    <TableRow>
                      <TableCell
                        colSpan={columns.length}
                        className="h-24 text-center"
                      >
                        No results.
                      </TableCell>
                    </TableRow>
                  </React.Fragment>
                )}
                <TableRow className="hover:bg-transparent data-[state=selected]:bg-transparent">
                  <TableCell colSpan={columns.length} className="text-center">
                    {hasMoreToLoad || isFetching || isLoading ? (
                      <Button
                        disabled={isFetching || isLoading}
                        onClick={() => fetchNextPage()}
                        variant="outline"
                      >
                        {isFetching ? (
                          <LoaderCircle className="mr-2 h-4 w-4 animate-spin" />
                        ) : null}
                        Load More
                      </Button>
                    ) : (
                      <p className="text-muted-foreground text-sm">
                        No more data to load (
                        <span className="font-mono font-medium">
                          {formatCompactNumber(
                            filterRows ?? table.getFilteredRowModel().rows.length,
                          )}
                        </span>{" "}
                        of{" "}
                        <span className="font-mono font-medium">
                          {formatCompactNumber(
                            totalRows ?? table.getCoreRowModel().rows.length,
                          )}
                        </span>{" "}
                        rows)
                      </p>
                    )}
                  </TableCell>
                </TableRow>
              </TableBody>
            </Table>
          </div>
          )}
        </div>
      </div>
      {sheetSlot}
      {floatingBarSlot}
    </DataTableProvider>
  );
}

/** The phone version of the table body: a sort picker and one card per row. */
function CardList<TData extends RowData>({
  table,
  renderCard,
  onRowClick,
  onScroll,
  more,
  busy,
  fetchNextPage,
}: {
  table: ReturnType<typeof useTable<DataTableFeatures, TData>>;
  renderCard: (row: Row<DataTableFeatures, TData>) => React.ReactNode;
  onRowClick: (row: Row<DataTableFeatures, TData>, isDetail: boolean) => void;
  onScroll: (e: React.UIEvent<HTMLElement>) => void;
  more: boolean;
  busy: boolean;
  fetchNextPage: () => void;
}) {
  const rows = table.getRowModel().rows;
  const sortable = table.getAllLeafColumns().filter((c) => c.getCanSort());
  const sort = table.state.sorting[0];
  const label = (id: string) => {
    const c = sortable.find((x) => x.id === id);
    const meta = c?.columnDef.meta as { label?: string } | undefined;
    return meta?.label ?? id;
  };
  return (
    <div className="z-0 flex min-h-0 flex-1 flex-col">
      {sortable.length ? (
        <div className="flex shrink-0 items-center gap-2 px-2 pb-2 text-xs">
          <label htmlFor="card-sort" className="text-muted-foreground">
            Sort by
          </label>
          <select
            id="card-sort"
            className="border-input bg-background h-9 min-w-0 flex-1 rounded-md border px-2"
            value={sort?.id ?? ""}
            onChange={(e) =>
              table.setSorting(e.target.value ? [{ id: e.target.value, desc: sort?.desc ?? true }] : [])
            }
          >
            {!sort ? <option value="">Default</option> : null}
            {sortable.map((c) => (
              <option key={c.id} value={c.id}>
                {label(c.id)}
              </option>
            ))}
          </select>
          <Button
            variant="outline"
            size="sm"
            className="h-9"
            disabled={!sort}
            onClick={() => sort && table.setSorting([{ id: sort.id, desc: !sort.desc }])}
          >
            {sort?.desc === false ? "Low → high" : "High → low"}
          </Button>
        </div>
      ) : null}
      <div className="min-h-0 flex-1 overflow-y-auto px-2 pb-3" onScroll={onScroll}>
        <ul className="flex flex-col gap-2">
          {rows.map((row) => (
            <li key={row.id}>
              <button
                type="button"
                id={row.id}
                onClick={() => onRowClick(row, row.getIsSelected())}
                className={cn(
                  "bg-card active:bg-muted w-full rounded-lg border p-3 text-left transition-colors",
                  row.getIsSelected() && "border-primary",
                )}
              >
                {renderCard(row)}
              </button>
            </li>
          ))}
        </ul>
        <div className="py-3 text-center">
          {more || busy ? (
            <Button disabled={busy} onClick={fetchNextPage} variant="outline">
              {busy ? <LoaderCircle className="mr-2 h-4 w-4 animate-spin" /> : null}
              Load more
            </Button>
          ) : (
            <p className="text-muted-foreground text-xs">
              {rows.length ? `All ${formatCompactNumber(rows.length)} shown` : "No results."}
            </p>
          )}
        </div>
      </div>
    </div>
  );
}

/**
 * The filter controls column. Collapsing animates `width` — `display` can't be
 * transitioned — so the inner wrapper holds its own width and the content
 * slides out of view instead of reflowing on every frame. Mirrors the shadcn
 * sidebar's `transition-[width] duration-200 ease-linear`.
 */
function FilterPanel({ children }: { children: React.ReactNode }) {
  const { open } = useControls();

  return (
    <div
      // `hidden sm:flex` is the breakpoint only; the collapsed state is `w-0`,
      // which leaves the filters focusable — hence `inert`.
      inert={!open}
      className={cn(
        "h-full w-full flex-col sm:w-(--controls-width) sm:shrink-0",
        "sm:group-data-[expanded=false]/controls:w-0",
        "hidden overflow-hidden transition-[width] duration-200 ease-linear sm:flex",
        "motion-reduce:transition-none",
      )}
    >
      <div className="flex h-full w-full flex-col sm:w-(--controls-width)">
        {children}
      </div>
    </div>
  );
}

/**
 * REMINDER: this is the heaviest component in the table if lots of rows
 * Some other components are rendered more often necessary, but are fixed size (not like rows that can grow in height)
 * e.g. DataTableFilterControls, DataTableFilterCommand, DataTableToolbar, DataTableHeader
 */

function Row<TData extends RowData>({
  row,
  selected,
  isMultiSelect,
  onRowClick,
  getRowClassName,
}: {
  row: Row<DataTableFeatures, TData>;
  // REMINDER: row.getIsSelected(); - just for memoization
  selected?: boolean;
  // Whether the table renders a select column (multi-select + detail sheet)
  isMultiSelect: boolean;
  onRowClick: (row: Row<DataTableFeatures, TData>, isDetail: boolean) => void;
  /**
   * REMINDER: taken as a prop rather than read back off
   * `row.table.options.meta`. Compiled, `cn(..., row.table.options.meta
   * ?.getRowClassName?.(row))` caches on `row` identity alone — the callback is
   * invisible to the compiler behind that method chain — so the class was
   * computed once per row object and never again. This row used to subscribe to
   * `live` to force the recompute; the subscription re-rendered every row on
   * every toggle and changed nothing. As a prop the callback is a real
   * dependency of both the compiler and the `MemoizedRow` comparator, so the
   * class follows live mode and nothing else re-renders for it.
   */
  getRowClassName?: (row: Row<DataTableFeatures, TData>) => string;
}) {
  /**
   * REMINDER: selects a boolean, not the uuid itself, so `useSyncExternalStore`
   * bails out for every row whose detail state did not flip. `isMultiSelect`
   * belongs *inside* the selector: in single-select mode `DataTableStoreSync`
   * still writes the selected row id to `uuid`, and folding the flag in keeps
   * that write from waking any row at all.
   */
  const isDetail = useFilterState((s) => isMultiSelect && s.uuid === row.id);

  const handleClick = React.useCallback(() => {
    onRowClick(row, isDetail);
  }, [onRowClick, row, isDetail]);

  return (
    <TableRow
      id={row.id}
      tabIndex={0}
      // Single-select: data-state="selected" for the selected row
      // Multi-select: data-detail + data-checked are independent (a row can be both)
      data-state={!isMultiSelect && selected ? "selected" : undefined}
      data-detail={isDetail ? "" : undefined}
      data-checked={isMultiSelect && selected ? "" : undefined}
      onClick={handleClick}
      onKeyDown={(event) => {
        if (event.key === "Enter") {
          event.preventDefault();
          handleClick();
        }
      }}
      className={cn(
        "[&>:not(:last-child)]:border-r",
        "outline-primary focus-visible:bg-muted/50 outline-1 -outline-offset-1 transition-colors outline-none focus-visible:outline-solid",
        "data-[state=selected]:outline-solid",
        "data-detail:outline-solid",
        "data-checked:bg-muted/50",
        getRowClassName?.(row),
      )}
    >
      {/*
        REMINDER: the cells read table state behind method calls
        (`row.getVisibleCells()` → `columnVisibility` + `columnOrder`,
        `row.getIsSelected()` in the select column's checkbox), which the React
        Compiler cannot see. Compiled, it caches this callback on `row` identity
        and the `<Subscribe>` element on that callback, so the whole subtree is
        an unchanged element that React bails out of re-rendering — no prop
        change on `Row`, and no parent re-render, can reach it. Every slice the
        cells render from therefore has to be selected here: `Subscribe`'s own
        store subscription is the only thing that re-runs them. That is what
        lets the rest of the file stay compiled instead of opting out with
        "use no memo".
        https://tanstack.com/table/latest/docs/framework/react/guide/react-compiler
      */}
      <Subscribe
        source={row.table.store}
        selector={(state) => ({
          columnVisibility: state.columnVisibility,
          columnOrder: state.columnOrder,
          // REMINDER: this row's own selection, not the whole `rowSelection`
          // map — `shallow` then re-renders the rows that actually flipped
          // instead of every mounted row on every checkbox click.
          selected: state.rowSelection?.[row.id] ?? false,
        })}
      >
        {() =>
          row.getVisibleCells().map((cell) => (
            <TableCell
              key={cell.id}
              style={columnSizeStyle(
                cell.column,
                `--col-${cell.column.id.replaceAll(".", "-")}-size`,
                "max",
              )}
              className={cn(
                "border-border truncate border-b",
                cell.column.columnDef.meta?.cellClassName,
              )}
            >
              {flexRender(cell.column.columnDef.cell, cell.getContext())}
            </TableCell>
          ))
        }
      </Subscribe>
    </TableRow>
  );
}

/**
 * REMINDER: this comparator cannot be dropped in favour of the React Compiler.
 * `createCoreRowModel` memoizes on `[table.options.data]`, so every
 * `fetchNextPage` rebuilds the core row model and hands back a *new* `row`
 * object for every already-rendered row. Comparing by `row.id` says "same row,
 * same render" — a fact about this table that the compiler cannot infer, since
 * it can only ever key on the identity it is given. Without it, each page fetch
 * re-runs `cn()` (tailwind-merge), `getVisibleCells()` and a full reconcile for
 * every row on screen, and that count only grows as you scroll.
 *
 * REMINDER: the id alone is not enough. A row action edits a row in place —
 * same id, new contents — and comparing ids only holds the old cells on screen
 * until a filter change or a reload rebuilds the table (a delete looks like it
 * works, because the row leaves the list entirely). `row.original` is the
 * identity of the underlying record, so a row the server changed always
 * re-renders.
 *
 * It costs the memo nothing on the path it was written for: `fetchNextPage`
 * appends a page and leaves the earlier ones referentially untouched, so
 * `original` is identical for every row already on screen. A full refetch is
 * the other story — react-query's `replaceEqualDeep` bails out of non-plain
 * values, and one `Date` on the row (`date`, here) is enough to make it hand
 * back a fresh object for every row, changed or not. So an action's
 * invalidation re-renders the mounted rows once. That is the price of never
 * showing a stale row, and it is paid per action, not per scroll.
 */
const MemoizedRow = React.memo(
  Row,
  (prev, next) =>
    prev.row.id === next.row.id &&
    prev.row.original === next.row.original &&
    prev.selected === next.selected &&
    prev.isMultiSelect === next.isMultiSelect &&
    prev.onRowClick === next.onRowClick &&
    // Changes when live mode is toggled — see the prop's own reminder.
    prev.getRowClassName === next.getRowClassName,
) as typeof Row;
