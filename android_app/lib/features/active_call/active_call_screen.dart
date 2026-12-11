import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../app/theme.dart';
import '../../core/network/api_models.dart';
import '../../services/livekit_service.dart';
import '../approvals/approval_sheet.dart';
import '../call_state/call_controller.dart';

class ActiveCallScreen extends ConsumerWidget {
  const ActiveCallScreen({super.key});

  String _formatDuration(int totalSeconds) {
    final mins = (totalSeconds ~/ 60).toString().padLeft(2, '0');
    final secs = (totalSeconds % 60).toString().padLeft(2, '0');
    return '$mins:$secs';
  }

  String _connectionLabel(LiveKitVoiceState voice) {
    switch (voice.phase) {
      case VoiceConnectionPhase.connecting:
        return 'Connecting to LiveKit…';
      case VoiceConnectionPhase.connected:
        return voice.agentPresent
            ? 'LiveKit Connected'
            : 'Connected • Waiting for Antigravity';
      case VoiceConnectionPhase.reconnecting:
        return 'Reconnecting…';
      case VoiceConnectionPhase.disconnected:
        return 'Disconnected';
      case VoiceConnectionPhase.idle:
        return 'Initializing…';
    }
  }

  String _agentStateLabel(AgentVoiceState st) {
    switch (st) {
      case AgentVoiceState.listening:
        return 'Listening';
      case AgentVoiceState.thinking:
        return 'Thinking';
      case AgentVoiceState.speaking:
        return 'Speaking';
      case AgentVoiceState.idle:
        return 'Ready';
    }
  }

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final state = ref.watch(appControllerProvider);
    final controller = ref.read(appControllerProvider.notifier);
    final voice = state.voiceState;
    final pendingApprovals = state.pendingApprovals;

    return Scaffold(
      backgroundColor: AppTheme.background,
      body: SafeArea(
        child: Column(
          children: [
            Padding(
              padding: const EdgeInsets.fromLTRB(20, 16, 20, 12),
              child: Row(
                children: [
                  Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      const Text(
                        'ANTIGRAVITY',
                        style: TextStyle(
                          color: AppTheme.textSecondary,
                          fontSize: 11,
                          letterSpacing: 1.4,
                          fontWeight: FontWeight.w600,
                        ),
                      ),
                      const SizedBox(height: 2),
                      Text(
                        _connectionLabel(voice),
                        style: TextStyle(
                          color: voice.phase == VoiceConnectionPhase.connected
                              ? AppTheme.success
                              : AppTheme.textSecondary,
                          fontSize: 13,
                          fontWeight: FontWeight.w500,
                        ),
                      ),
                    ],
                  ),
                  const Spacer(),
                  Container(
                    padding: const EdgeInsets.symmetric(
                      horizontal: 10,
                      vertical: 5,
                    ),
                    decoration: BoxDecoration(
                      color: AppTheme.surface,
                      borderRadius: BorderRadius.circular(16),
                      border: Border.all(color: AppTheme.border),
                    ),
                    child: Text(
                      _agentStateLabel(voice.agentVoiceState),
                      style: TextStyle(
                        color: voice.agentVoiceState == AgentVoiceState.speaking
                            ? AppTheme.accent
                            : AppTheme.textPrimary,
                        fontSize: 12,
                        fontWeight: FontWeight.w600,
                      ),
                    ),
                  ),
                  const SizedBox(width: 10),
                  Text(
                    _formatDuration(state.callDurationSeconds),
                    style: const TextStyle(
                      color: AppTheme.textPrimary,
                      fontSize: 15,
                      fontWeight: FontWeight.w600,
                      fontFeatures: [FontFeature.tabularFigures()],
                    ),
                  ),
                ],
              ),
            ),
            if (state.errorBanner != null)
              Padding(
                padding: const EdgeInsets.symmetric(horizontal: 20),
                child: Container(
                  width: double.infinity,
                  margin: const EdgeInsets.only(bottom: 8),
                  padding: const EdgeInsets.all(10),
                  decoration: BoxDecoration(
                    color: AppTheme.danger.withValues(alpha: 0.12),
                    borderRadius: BorderRadius.circular(10),
                    border: Border.all(color: AppTheme.danger.withValues(alpha: 0.5)),
                  ),
                  child: Text(
                    state.errorBanner!,
                    style: const TextStyle(color: AppTheme.danger, fontSize: 12),
                  ),
                ),
              ),
            if (pendingApprovals.isNotEmpty)
              Padding(
                padding: const EdgeInsets.fromLTRB(20, 4, 20, 10),
                child: ApprovalCard(
                  approval: pendingApprovals.first,
                  isBusy: state.approvalInFlightIds
                      .contains(pendingApprovals.first.approvalId),
                  onApprove: () => controller.decideApproval(
                    approvalId: pendingApprovals.first.approvalId,
                    decision: 'approve',
                  ),
                  onReject: () => controller.decideApproval(
                    approvalId: pendingApprovals.first.approvalId,
                    decision: 'reject',
                  ),
                ),
              ),
            if (state.taskProgress.isNotEmpty)
              SizedBox(
                height: 40,
                child: ListView.separated(
                  padding: const EdgeInsets.symmetric(horizontal: 20),
                  scrollDirection: Axis.horizontal,
                  itemCount: state.taskProgress.length,
                  separatorBuilder: (_, _) => const SizedBox(width: 8),
                  itemBuilder: (_, index) {
                    final item = state.taskProgress[index];
                    final done = item.status == 'completed';
                    final failed = item.status == 'failed';
                    return Container(
                      padding: const EdgeInsets.symmetric(
                          horizontal: 10, vertical: 6),
                      decoration: BoxDecoration(
                        color: AppTheme.surface,
                        borderRadius: BorderRadius.circular(10),
                        border: Border.all(color: AppTheme.border),
                      ),
                      child: Row(
                        mainAxisSize: MainAxisSize.min,
                        children: [
                          Icon(
                            done
                                ? Icons.check_circle_outline
                                : (failed
                                    ? Icons.error_outline
                                    : Icons.sync_rounded),
                            size: 14,
                            color: done
                                ? AppTheme.success
                                : (failed ? AppTheme.danger : AppTheme.accent),
                          ),
                          const SizedBox(width: 6),
                          Text(
                            item.title,
                            style: const TextStyle(
                              color: AppTheme.textSecondary,
                              fontSize: 12,
                            ),
                          ),
                        ],
                      ),
                    );
                  },
                ),
              ),
            const SizedBox(height: 8),
            Expanded(
              child: state.transcripts.isEmpty
                  ? const Center(
                      child: Padding(
                        padding: EdgeInsets.all(32),
                        child: Text(
                          'Speak naturally. Live transcripts and Antigravity responses will appear here.',
                          textAlign: TextAlign.center,
                          style: TextStyle(
                            color: AppTheme.textSecondary,
                            fontSize: 14,
                          ),
                        ),
                      ),
                    )
                  : ListView.builder(
                      padding: const EdgeInsets.symmetric(
                          horizontal: 20, vertical: 8),
                      itemCount: state.transcripts.length,
                      itemBuilder: (_, index) {
                        final entry = state.transcripts[index];
                        final isUser = entry.speaker == 'user';
                        return Align(
                          alignment: isUser
                              ? Alignment.centerRight
                              : Alignment.centerLeft,
                          child: Container(
                            margin: const EdgeInsets.only(bottom: 10),
                            padding: const EdgeInsets.symmetric(
                                horizontal: 14, vertical: 10),
                            constraints: BoxConstraints(
                              maxWidth:
                                  MediaQuery.of(context).size.width * 0.78,
                            ),
                            decoration: BoxDecoration(
                              color: isUser
                                  ? AppTheme.accent.withValues(alpha: 0.2)
                                  : AppTheme.surface,
                              borderRadius: BorderRadius.circular(14),
                              border: Border.all(
                                color: isUser
                                    ? AppTheme.accent.withValues(alpha: 0.4)
                                    : AppTheme.border,
                              ),
                            ),
                            child: Column(
                              crossAxisAlignment: CrossAxisAlignment.start,
                              children: [
                                Text(
                                  isUser ? 'You' : 'Antigravity',
                                  style: const TextStyle(
                                    color: AppTheme.textSecondary,
                                    fontSize: 11,
                                    fontWeight: FontWeight.w600,
                                  ),
                                ),
                                const SizedBox(height: 4),
                                Text(
                                  entry.text,
                                  style: const TextStyle(
                                    color: AppTheme.textPrimary,
                                    fontSize: 14,
                                    height: 1.35,
                                  ),
                                ),
                              ],
                            ),
                          ),
                        );
                      },
                    ),
            ),
            Container(
              padding: const EdgeInsets.fromLTRB(20, 14, 20, 22),
              decoration: const BoxDecoration(
                color: AppTheme.surface,
                border: Border(top: BorderSide(color: AppTheme.border)),
              ),
              child: Row(
                mainAxisAlignment: MainAxisAlignment.spaceEvenly,
                children: [
                  _ControlButton(
                    icon: voice.isMuted ? Icons.mic_off : Icons.mic,
                    label: voice.isMuted ? 'Unmute' : 'Mute',
                    selected: voice.isMuted,
                    onTap: controller.toggleMute,
                  ),
                  _ControlButton(
                    icon: voice.isSpeakerOn
                        ? Icons.volume_up
                        : Icons.hearing,
                    label: voice.isSpeakerOn ? 'Speaker' : 'Earpiece',
                    selected: voice.isSpeakerOn,
                    onTap: controller.toggleSpeaker,
                  ),
                  _ControlButton(
                    icon: Icons.stop_circle_outlined,
                    label: 'Cancel',
                    onTap: controller.cancelActiveTask,
                  ),
                  _ControlButton(
                    icon: Icons.call_end_rounded,
                    label: 'End',
                    backgroundColor: AppTheme.danger,
                    onTap: () => controller.endActiveCall(),
                  ),
                ],
              ),
            ),
          ],
        ),
      ),
    );
  }
}

class _ControlButton extends StatelessWidget {
  final IconData icon;
  final String label;
  final bool selected;
  final Color? backgroundColor;
  final VoidCallback onTap;

  const _ControlButton({
    required this.icon,
    required this.label,
    this.selected = false,
    this.backgroundColor,
    required this.onTap,
  });

  @override
  Widget build(BuildContext context) {
    final bg = backgroundColor ??
        (selected ? AppTheme.accent : AppTheme.surfaceElevated);
    return Column(
      mainAxisSize: MainAxisSize.min,
      children: [
        Material(
          color: bg,
          shape: const CircleBorder(),
          child: InkWell(
            customBorder: const CircleBorder(),
            onTap: onTap,
            child: SizedBox(
              width: 56,
              height: 56,
              child: Icon(icon, color: Colors.white, size: 24),
            ),
          ),
        ),
        const SizedBox(height: 6),
        Text(
          label,
          style: const TextStyle(
            color: AppTheme.textSecondary,
            fontSize: 12,
            fontWeight: FontWeight.w500,
          ),
        ),
      ],
    );
  }
}
