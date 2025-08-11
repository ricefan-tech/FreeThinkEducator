// If you are using Vercel/Next.js API routes, import types:
// import type { NextApiRequest, NextApiResponse } from 'next';
// If using Express, use:
// import type { Request, Response } from 'express';
// If you don't want to import types, use 'any' explicitly:

const allowCors = (fn: any) => async (req: any, res: any) => {
  // ...your CORS logic here...
  return fn(req, res);
};

export const hardcoded_handler = async (req: Request): Promise<Response> => {
    const { nodeId } = (await req.json()) as { nodeId?: string };

    // Default to 'start' if no nodeId is provided
    const current = nodeId || 'start';

    // Example graph structure for streaming texts
    const textGraph: Record<string, { text: string; next: string[] }> = {
      start: {
        text: "Welcome! Choose A or B.",
        next: ["A", "B"],
      },
      A: {
        text: "You chose path A. Next: C or D.",
        next: ["C", "D"],
      },
      B: {
        text: "You chose path B. Next: D.",
        next: ["D"],
      },
      C: {
        text: "You reached C. End.",
        next: ["end"],
      },
      D: {
        text: "You reached D. End.",
        next: ["end"],
      },
      end: {
        text: "This is the end.",
        next: [],
      },
    };

    const encoder = new TextEncoder();
    const node = textGraph[current];
    if (!node) {
      return new Response("Invalid nodeId", { status: 400 });
    }
    // Stream only the requested node as JSON
    const stream = new ReadableStream({
      start(controller) {
        const payload = { id: current, text: node.text, next: node.next };
        controller.enqueue(encoder.encode(`data: ${JSON.stringify(payload)}\n\n`));
        controller.enqueue(encoder.encode("data: [DONE]\n\n"));
        controller.close();
      },
    });

    const res = new Response(stream, {
      headers: {
        "Content-Type": "text/event-stream; charset=utf-8",
        "Access-Control-Allow-Credentials": "true",
        "Access-Control-Allow-Origin": "*",
        "Access-Control-Allow-Methods": "GET,OPTIONS,PATCH,DELETE,POST,PUT",
        "Access-Control-Allow-Headers":
          "X-CSRF-Token, X-Requested-With, Accept, Accept-Version, Content-Length, Content-MD5, Content-Type, Date, X-Api-Version",
      },
    });

    return res;
};