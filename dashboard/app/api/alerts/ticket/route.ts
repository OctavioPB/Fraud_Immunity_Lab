import { NextRequest, NextResponse } from "next/server";

const API_BASE = process.env.API_URL ?? "http://localhost:8000";

/** Exchange the httpOnly login cookie for a short-lived alert feed ticket. */
export async function POST(req: NextRequest): Promise<NextResponse> {
  const token = req.cookies.get("access_token")?.value;
  if (!token) return NextResponse.json({ error: "Not logged in" }, { status: 401 });

  try {
    const res = await fetch(`${API_BASE}/ws/ticket`, {
      method: "POST",
      headers: { Authorization: `Bearer ${token}` },
      cache: "no-store",
    });
    if (!res.ok) return NextResponse.json({ error: "Ticket refused" }, { status: res.status });
    return NextResponse.json(await res.json());
  } catch {
    return NextResponse.json({ error: "API unavailable" }, { status: 503 });
  }
}
