import { NextResponse } from 'next/server';
import { getBackendApiV1BaseUrl } from '@/lib/apiBase';

// Forwards the query string unchanged (repeated params such as ?orcid=..&orcid=.. included)
// and passes the backend's status and message through.
export async function GET(request) {
  try {
    const { search } = new URL(request.url);
    const response = await fetch(`${getBackendApiV1BaseUrl()}/raid/by-contributor${search}`, {
      headers: { Accept: 'application/json' },
    });
    const responseText = await response.text();
    let body;
    try {
      body = JSON.parse(responseText);
    } catch {
      body = { error: responseText || response.statusText };
    }
    return NextResponse.json(body, { status: response.status });
  } catch (error) {
    console.error('Error calling RAiD by-contributor:', error);
    return NextResponse.json({ error: 'RAiD search is unavailable right now' }, { status: 502 });
  }
}
