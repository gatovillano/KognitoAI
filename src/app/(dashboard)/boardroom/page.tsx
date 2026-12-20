'use client';

import React from 'react';
import { BoardroomHub } from '@/components/kogniboard/BoardroomHub';
import '@/components/kogniboard/boardroom-theme.css';

export default function BoardroomPage() {
  return (
    <div className="kb-root p-4 md:p-6 max-w-[88rem] mx-auto h-[calc(100vh-3.5rem)]">
      <BoardroomHub />
    </div>
  );
}
