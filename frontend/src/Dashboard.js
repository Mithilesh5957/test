import React from 'react';

const VideoPlayer = ({ url, label }) => (
  <div className="relative bg-black rounded-lg overflow-hidden aspect-video border border-slate-700 shadow-md">
    <div className="absolute top-2 left-2 bg-black/60 px-2 py-0.5 rounded text-[10px] text-white font-mono z-10">
      {label}
    </div>
    <img
      src={url}
      alt={label}
      className="w-full h-full object-cover"
      onError={(e) => {
        e.target.onerror = null;
        e.target.style.display = 'none';
        e.target.parentNode.classList.add('flex', 'items-center', 'justify-center');
        e.target.parentNode.innerHTML += '<span class="text-xs text-slate-500 font-mono">NO SIGNAL</span>';
      }}
    />
  </div>
);

const Dashboard = ({ scoutIp, scoutStatus, missionStatus }) => {
  // Generate URLs based on IP
  const rgbUrl = `http://${scoutIp}:5000/video_rgb`;
  const thermalUrl = `http://${scoutIp}:5000/video_thermal`;

  // Banner Logic
  const isSearching = missionStatus === 'SEARCHING';
  const statusColor = isSearching ? 'bg-green-500/10 border-green-500/50 text-green-400' : 'bg-yellow-500/10 border-yellow-500/50 text-yellow-400';
  const statusText = isSearching ? "🟢 SEARCHING (AI ACTIVE)" : "🟡 STANDBY (IDLE)";

  return (
    <div className="p-4 bg-slate-900 border-b border-slate-700">
      {/* Mission Status Banner */}
      <div className={`mb-4 px-3 py-2 rounded border flex items-center justify-center font-mono font-bold text-xs tracking-widest ${statusColor}`}>
        STATUS: {statusText}
      </div>

      <div className="flex justify-between items-center mb-4">
        <h2 className="text-sm font-bold text-white tracking-wider flex items-center gap-2">
          <span className="text-blue-500">III</span> VISION SYSTEM
        </h2>

        {/* Status Indicator */}
        <div className="flex items-center gap-2 bg-slate-800 px-3 py-1 rounded-full border border-slate-700">
          <span className="text-[10px] text-slate-400 font-bold uppercase">Scout AI Core</span>
          <div className={`w-2 h-2 rounded-full shadow-[0_0_8px] ${scoutStatus === 'ONLINE' ? 'bg-green-500 shadow-green-500/50 animate-pulse' : 'bg-red-500 shadow-red-500/50'}`}></div>
        </div>
      </div>

      <div className="grid grid-cols-2 gap-4">
        <VideoPlayer url={rgbUrl} label="OPTICAL: RGB-4K" />
        <VideoPlayer url={thermalUrl} label="THERMAL: LWIR" />
      </div>
    </div>
  );
};

export default Dashboard;
