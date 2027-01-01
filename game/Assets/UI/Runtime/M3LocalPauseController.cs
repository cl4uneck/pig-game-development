using System;
using UnityEngine.UIElements;

namespace Pig.UI.M3
{
    /// <summary>
    /// local-pause.uxml. Online-safe local pause (ADR-013 / ZR-20): the overlay is purely presentational.
    /// It never changes Time.timeScale, never stops host ticks or vote timers and never casts a vote.
    /// </summary>
    public sealed class M3LocalPauseController : M3ScreenController
    {
        public enum SessionRole { Host, Guest }

        readonly VisualElement _screen, _pauseMenu, _confirmation, _onlineNotice, _hostNotice, _guestNotice;
        readonly Button _resume, _settings, _requestLeave, _cancelLeave, _confirmLeave;
        SessionRole _role;

        public event Action ResumeRequested;
        public event Action SettingsRequested;
        public event Action LeaveConfirmed;

        public bool IsOpen { get; private set; }
        public bool IsConfirmingLeave { get; private set; }
        public bool Online { get; private set; }
        /// <summary>Always false: a local pause overlay never freezes the shared simulation.</summary>
        public bool BlocksSimulation => false;
        /// <summary>Always false: opening the overlay is not a vote.</summary>
        public bool CastsVote => false;

        public M3LocalPauseController(VisualElement root, M3UiLocalization loc) : base(root, loc)
        {
            _screen = Root.Q("local-pause");
            _pauseMenu = Root.Q("pause-menu");
            _confirmation = Root.Q("leave-session-confirmation");
            _onlineNotice = Root.Q("pause-online-notice");
            _hostNotice = Root.Q("leave-host-notice");
            _guestNotice = Root.Q("leave-guest-notice");
            _resume = Root.Q<Button>("resume-game");
            _settings = Root.Q<Button>("open-settings");
            _requestLeave = Root.Q<Button>("request-leave-session");
            _cancelLeave = Root.Q<Button>("cancel-leave-session");
            _confirmLeave = Root.Q<Button>("confirm-leave-session");
            if (_screen == null || _resume == null || _confirmation == null)
                throw new ArgumentException("root does not contain local-pause.uxml");
            _resume.clicked += () => { Close(); ResumeRequested?.Invoke(); };
            _settings.clicked += () => SettingsRequested?.Invoke();
            _requestLeave.clicked += RequestLeave;
            _cancelLeave.clicked += CancelLeave;
            _confirmLeave.clicked += () => LeaveConfirmed?.Invoke();
            SetVisible(_screen, false);
        }

        public void Open(bool online, SessionRole role)
        {
            Online = online;
            _role = role;
            IsOpen = true;
            IsConfirmingLeave = false;
            SetVisible(_screen, true);
            SetVisible(_pauseMenu, true);
            SetVisible(_confirmation, false);
            SetVisible(_hostNotice, false);
            SetVisible(_guestNotice, false);
            SetVisible(_onlineNotice, online);
            FocusButton("resume-game");
        }

        public void Close()
        {
            IsOpen = false;
            IsConfirmingLeave = false;
            SetVisible(_screen, false);
        }

        public void RequestLeave()
        {
            if (!IsOpen) return;
            IsConfirmingLeave = true;
            SetVisible(_pauseMenu, false);
            SetVisible(_confirmation, true);
            SetVisible(_hostNotice, _role == SessionRole.Host);
            SetVisible(_guestNotice, _role == SessionRole.Guest);
            FocusButton("cancel-leave-session");
        }

        public void CancelLeave()
        {
            if (!IsConfirmingLeave) return;
            IsConfirmingLeave = false;
            SetVisible(_confirmation, false);
            SetVisible(_hostNotice, false);
            SetVisible(_guestNotice, false);
            SetVisible(_pauseMenu, true);
            FocusButton("request-leave-session"); // returnFocus
        }

        protected override bool OnCancel()
        {
            if (!IsOpen) return false;
            if (IsConfirmingLeave) CancelLeave();
            else { Close(); ResumeRequested?.Invoke(); }
            return true;
        }
    }
}
