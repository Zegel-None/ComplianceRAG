import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { normalizeDragRect } from "../lib/bbox";
import { PdfPageView } from "./PdfPageView";

vi.mock("../lib/pdfjs", () => ({
  openPdf: () => ({
    destroy: vi.fn(),
    promise: Promise.resolve({
      numPages: 5,
      getPage: async () => ({
        getViewport: ({ scale }: { scale: number }) => ({ width: 500 * scale, height: 800 * scale }),
        render: () => ({ promise: Promise.resolve() }),
        cleanup: vi.fn(),
      }),
    }),
  }),
}));

describe("normalizeDragRect, PdfPageView #D93025 locating arrow & canvas drag selection", () => {
  it("converts pixel drag coords to TOPLEFT normalized [x0, y0, x1, y1] rounded to 4 decimals", () => {
    expect(normalizeDragRect(50, 100, 350, 500, 500, 1000)).toEqual([0.1, 0.1, 0.7, 0.5]);
    expect(normalizeDragRect(425.123, 810, -20, 123.456, 500, 1000)).toEqual([0, 0.1235, 0.8502, 0.81]);
    expect(normalizeDragRect(100, 100, 100, 100, 500, 1000)).toBeNull();
  });

  it("renders the #D93025 locating red arrow at target bbox midpoint, muted sibling arrows, and continuous pages", async () => {
    const getContextSpy = vi
      .spyOn(HTMLCanvasElement.prototype, "getContext")
      .mockReturnValue({} as CanvasRenderingContext2D);
    render(
      <PdfPageView
        data={new Uint8Array([0x25, 0x50, 0x44, 0x46]).buffer}
        pageNumber={2}
        highlights={[[0.1, 0.2, 0.88, 0.4]]}
        siblingHighlights={[[0.1, 0.6, 0.88, 0.7]]}
        scrollMode="continuous"
        scale={1}
      />,
    );
    await waitFor(() => expect(screen.getByText(/第 2 页 \/ 共 5 页/)).toBeInTheDocument());

    const arrow = screen.getByTestId("pdf-red-arrow");
    expect(arrow).toHaveStyle({ top: "30%" });
    expect(arrow.querySelector("path")).toHaveAttribute("fill", "#D93025");

    const siblingArrow = screen.getByTestId("pdf-sibling-red-arrow");
    expect(siblingArrow).toHaveStyle({ top: "65%" });

    expect(screen.getByTestId("pdf-continuous-page-1")).toBeInTheDocument();
    expect(screen.getByTestId("pdf-continuous-page-3")).toBeInTheDocument();
    getContextSpy.mockRestore();
  });

  it("draws a live dashed selection box and emits normalized TOPLEFT crop_bbox on mouseup", async () => {
    const getContextSpy = vi
      .spyOn(HTMLCanvasElement.prototype, "getContext")
      .mockReturnValue({} as CanvasRenderingContext2D);
    const onSelect = vi.fn();
    render(
      <PdfPageView
        data={new Uint8Array([0x25, 0x50, 0x44, 0x46]).buffer}
        pageNumber={1}
        scale={1}
        selectable
        onSelectBbox={onSelect}
      />,
    );
    await waitFor(() => expect(screen.getByText(/共 5 页/)).toBeInTheDocument());
    expect(screen.getByTestId("pdf-select-hint")).toBeInTheDocument();

    const stage = screen.getByTestId("pdf-canvas-stage");
    vi.spyOn(stage, "getBoundingClientRect").mockReturnValue({
      left: 100,
      top: 50,
      right: 500,
      bottom: 850,
      width: 400,
      height: 800,
      x: 100,
      y: 50,
      toJSON: () => ({}),
    });

    fireEvent.mouseDown(stage, { button: 0, clientX: 150, clientY: 130 });
    fireEvent.mouseMove(window, { clientX: 390, clientY: 610 });

    const liveBox = screen.getByTestId("drag-selection-box");
    expect(liveBox).toHaveStyle({ left: "12.5%", top: "10%", width: "60%", height: "60%" });

    fireEvent.mouseUp(window, { clientX: 390, clientY: 610 });
    expect(onSelect).toHaveBeenCalledTimes(1);
    expect(onSelect).toHaveBeenCalledWith([0.125, 0.1, 0.725, 0.7]);
    expect(screen.queryByTestId("drag-selection-box")).not.toBeInTheDocument();

    getContextSpy.mockRestore();
  });
});
