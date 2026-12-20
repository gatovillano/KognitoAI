'use client';

import React, { useEffect } from 'react';
import { DndProvider } from 'react-dnd';
import { HTML5Backend } from 'react-dnd-html5-backend';
import { useRouter } from 'next/navigation';
import { useAuth } from '@/contexts/AuthContext';
import { WorkspaceProvider } from '@/contexts/WorkspaceContext';
import { AppShell } from '@/components/AppShell';
import { WorkspaceTitleProvider } from '@/contexts/WorkspaceTitleContext';
import { Toaster } from '@/components/ui/sonner';
import Image from 'next/image';

import { WebSocketProvider } from '@/contexts/WebSocketContext';
import { ChatThreadsProvider } from '@/contexts/ChatThreadsContext';
import { TaskProvider } from '@/contexts/TaskContext';
import { ProactiveInsightNotifier } from '@/components/ProactiveInsightNotifier';
import { ExtensionUpdateNotifier } from '@/components/ExtensionUpdateNotifier';

export default function DashboardLayout({
  children,
}: {
  children: React.ReactNode;
}) {
  const { user, isLoading } = useAuth();
  const router = useRouter();

  useEffect(() => {
    if (!isLoading && !user) {
      router.push('/login');
    }
  }, [user, isLoading, router]);

  if (isLoading || !user) {
    return (
      <div className="flex h-screen w-full items-center justify-center bg-background">
        <div className="flex flex-col items-center gap-2">
            <Image src="/logo-simple.png" alt="Kognito" width={40} height={40} className="animate-pulse" />
            <p className="text-muted-foreground"></p>
        </div>
      </div>
    );
  }

  return (
    <WorkspaceProvider>
      <WebSocketProvider>
        <ChatThreadsProvider>
          <TaskProvider>
            <ProactiveInsightNotifier />
            <ExtensionUpdateNotifier />
            <DndProvider backend={HTML5Backend}>
              <WorkspaceTitleProvider>
                <AppShell>
                  {React.isValidElement(children) ? children : null}
                </AppShell>
              </WorkspaceTitleProvider>
            </DndProvider>
          </TaskProvider>
        </ChatThreadsProvider>
      </WebSocketProvider>
    </WorkspaceProvider>
  );
}
