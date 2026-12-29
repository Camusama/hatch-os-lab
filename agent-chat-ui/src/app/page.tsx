"use client";

import { Thread } from "@/components/thread";
import { StreamProvider } from "@/providers/stream";
import { HubProvider } from "@/providers/hub";
import { ArtifactProvider } from "@/components/thread/artifact";
import { Toaster } from "@/components/ui/sonner";
import React from "react";

export default function DemoPage(): React.ReactNode {
  return (
    <React.Suspense fallback={<div>Loading (layout)...</div>}>
      <Toaster />
      <HubProvider>
        <StreamProvider>
          <ArtifactProvider>
            <Thread />
          </ArtifactProvider>
        </StreamProvider>
      </HubProvider>
    </React.Suspense>
  );
}
