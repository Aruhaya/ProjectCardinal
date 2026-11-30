import { StatusBar } from "./components/StatusBar";
import { Visualizer } from "./components/Visualizer";
import { ChatPanel } from "./components/ChatPanel";
import { InputBar } from "./components/InputBar";
import { useWebSocket } from "./hooks/useWebSocket";
import { useAudioVisualizer } from "./hooks/useAudioVisualizer";

export default function App() {
  const {
    connectionStatus,
    assistantState,
    messages,
    pendingTools,
    systemStats,
    budget,
    sendMessage,
    sendUserText,
    respondToTool,
  } = useWebSocket();

  const { frequencyData } = useAudioVisualizer(assistantState);

  const handleToggleMic = () => {
    if (assistantState === "listening") {
      sendMessage("stop_listening");
    } else {
      sendMessage("start_listening");
    }
  };

  return (
    <div className="min-h-screen w-full bg-[#0a0a0f] flex items-center justify-center p-0 sm:p-4">
      <div className="w-full sm:max-w-[440px] h-screen sm:h-[820px] sm:max-h-[92vh] flex flex-col bg-[#11111d] sm:rounded-2xl border border-white/10 shadow-[0_0_50px_rgba(0,212,255,0.08)] overflow-hidden">
        <StatusBar systemStats={systemStats} budget={budget} />

        <div className="border-b border-white/5 bg-gradient-to-b from-[#0a0a12] to-[#11111d]">
          <Visualizer state={assistantState} frequencyData={frequencyData} />
        </div>

        <ChatPanel
          messages={messages}
          pendingTools={pendingTools}
          onToolRespond={respondToTool}
        />

        <InputBar
          connectionStatus={connectionStatus}
          assistantState={assistantState}
          onSend={sendUserText}
          onToggleMic={handleToggleMic}
        />
      </div>
    </div>
  );
}
