import {
  createParser,
  ParsedEvent,
  ReconnectInterval,
} from "eventsource-parser";

export type ChatGPTAgent = "user" | "system";

export interface ChatGPTMessage {
  role: ChatGPTAgent;
  content: string;
}

export interface OpenAIStreamPayload {
  model: string;
  messages: ChatGPTMessage[];
  temperature: number;
  top_p: number;
  frequency_penalty: number;
  presence_penalty: number;
  max_tokens: number;
  stream: boolean;
  n: number;
}

// @ts-ignore
const api_key = process.env.OPEN_AI_API_KEY ?? "";

export async function OpenAIStream(payload: { user_id: string; task: string; input_text: string }) {
  // For this backend, we do not need OpenAI API key
  const encoder = new TextEncoder();
  const decoder = new TextDecoder();
  let counter = 0;

  // Call your FastAPI backend
  const res = await fetch("http://localhost:8000/tutor", {
    headers: {
      "Content-Type": "application/json",
    },
    method: "POST",
    body: JSON.stringify(payload),
  });

  // Read the response as JSON (not a stream)
  const data = await res.json();
  // Combine corrected_text and personalized_exercises for streaming output
  const output = `Corrected: ${data.corrected_text}\n\nExercises: ${data.personalized_exercises}`;

  const stream = new ReadableStream({
    async start(controller) {
      const queue = encoder.encode(output);
      controller.enqueue(queue);
      controller.close();
    },
  });

  return stream;
}

if (api_key === "") {
  throw new Error("Missing env var from OpenAI");
}

export const config = {
  runtime: "edge",
};

const allowCors = fn => async (req, res) => {
  if (req.method === 'OPTIONS') {
    res.status(200).end()
    return
  }
  return await fn(req, res)
}

const handler = async (req: Request): Promise<Response> => {
  const { user_id, task, input_text } = (await req.json()) as {
    user_id?: string;
    task?: string;
    input_text?: string;
  };

  if (!user_id || !task || !input_text) {
    return new Response("Missing user_id, task, or input_text in the request", { status: 400 });
  }

  const payload = { user_id, task, input_text };
  const stream = await OpenAIStream(payload);
  const res = new Response(stream, {
    headers: {
      "Content-Type": "text/html; charset=utf-8",
    },
  });
  res.headers.set("Access-Control-Allow-Credentials", "true");
  res.headers.set("Access-Control-Allow-Origin", "*");
  res.headers.set(
    "Access-Control-Allow-Methods",
    "GET,OPTIONS,PATCH,DELETE,POST,PUT"
  );
  res.headers.set(
    "Access-Control-Allow-Headers",
    "X-CSRF-Token, X-Requested-With, Accept, Accept-Version, Content-Length, Content-MD5, Content-Type, Date, X-Api-Version"
  );
  return res;
};

export default (handler);
