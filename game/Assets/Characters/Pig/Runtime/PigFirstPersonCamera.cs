#nullable enable
using UnityEngine;

namespace Pig.Characters
{
    /// <summary>
    /// First-person view of the pig (roadmap 2.6): the camera sits on the rig socket <c>head_cam</c> and looks
    /// along the snout with the snout disc (пятак) in the lower part of the frame.
    /// The pitch that puts the snout at <see cref="snoutViewportY"/> is taken once from the rest pose, so the
    /// snout moves on screen with the head (eat, sniff) and the horizon is steadied by <see cref="stabilize"/>.
    /// Runs after <see cref="PigLegIK"/> (execution order 200 vs 100).
    /// </summary>
    [DefaultExecutionOrder(200)]
    [DisallowMultipleComponent]
    public sealed class PigFirstPersonCamera : MonoBehaviour
    {
        public Camera? targetCamera;
        [Tooltip("Pig model root (the object with PigLegIK). Defaults to this object.")]
        public Transform? pigModel;
        [Range(40f, 110f)] public float verticalFov = 80f;
        [Tooltip("Where the snout tip sits in the rest pose: 0 = bottom edge, 0.5 = centre.")]
        [Range(0.02f, 0.5f)] public float snoutViewportY = 0.2f;
        [Tooltip("0 = camera follows the head fully, 1 = only the yaw of the head (no pitch bob).")]
        [Range(0f, 1f)] public float stabilize = 0.25f;
        public float nearClip = 0.01f;
        [Tooltip("Offset from head_cam in the head frame (m): +z along the look direction, +y up.")]
        public Vector3 eyeOffset = new(0f, -0.01f, 0.02f);
        [Tooltip("Apply in LateUpdate in play mode. Off when a probe drives the pose itself.")]
        public bool applyInLateUpdate = true;

        public bool IsBound => _socket != null;
        /// <summary>Downward pitch (deg) added to the look direction, from the rest pose.</summary>
        public float PitchDown { get; private set; }
        public Transform? Socket => _socket;
        /// <summary>Snout tip in the socket frame (frontmost vertex of the rest mesh).</summary>
        public Vector3 SnoutLocal => _snoutLocal;

        private Transform? _socket;
        private Vector3 _lookLocal = Vector3.forward;
        private Vector3 _upLocal = Vector3.up;
        private Vector3 _snoutLocal;

        public void Bind()
        {
            var model = pigModel != null ? pigModel : transform;
            var sk = PigSkeleton.Bind(model);
            _socket = sk.HeadCam ?? sk.Head;
            var socketRest = sk.RestWorld(_socket);
            var inv = socketRest.inverse;
            var forward = sk.RestForward();
            _lookLocal = inv.MultiplyVector(forward).normalized;
            _upLocal = inv.MultiplyVector(model.up).normalized;

            // Snout tip: the frontmost vertex of the bind-pose mesh.
            var skin = sk.Skin;
            var mesh = skin.sharedMesh;
            var verts = mesh.vertices;
            var toWorld = skin.transform.localToWorldMatrix;
            float best = float.NegativeInfinity;
            var tip = PigSkeleton.RestPosition(socketRest);
            foreach (var v in verts)
            {
                var w = toWorld.MultiplyPoint3x4(v);
                float d = Vector3.Dot(w, forward);
                if (d > best)
                {
                    best = d;
                    tip = w;
                }
            }
            _snoutLocal = inv.MultiplyPoint3x4(tip);

            // Pitch: angle of the snout below the eye in the rest pose minus the angle of the viewport row.
            var eyeRest = socketRest.MultiplyPoint3x4(EyeOffsetLocal());
            var toSnout = tip - eyeRest;
            float below = Mathf.Atan2(-Vector3.Dot(toSnout, model.up), Mathf.Max(Vector3.Dot(toSnout, forward), 1e-4f)) * Mathf.Rad2Deg;
            float ndc = 1f - 2f * snoutViewportY;
            float row = Mathf.Atan(ndc * Mathf.Tan(0.5f * verticalFov * Mathf.Deg2Rad)) * Mathf.Rad2Deg;
            PitchDown = Mathf.Clamp(below - row, 0f, 45f);
        }

        private Vector3 EyeOffsetLocal() => eyeOffset.z * _lookLocal + eyeOffset.y * _upLocal + eyeOffset.x * Vector3.Cross(_upLocal, _lookLocal);

        private void LateUpdate()
        {
            if (applyInLateUpdate && Application.isPlaying) Apply();
        }

        /// <summary>Places <see cref="targetCamera"/> for the current pose.</summary>
        public void Apply()
        {
            if (_socket == null) Bind();
            var cam = targetCamera;
            if (cam == null || _socket == null) return;
            var look = _socket.TransformDirection(_lookLocal).normalized;
            var yaw = Vector3.ProjectOnPlane(look, Vector3.up);
            if (yaw.sqrMagnitude < 1e-8f) yaw = Vector3.ProjectOnPlane(_socket.TransformDirection(_upLocal), Vector3.up);
            yaw.Normalize();
            var dir = Vector3.Slerp(look, yaw, stabilize).normalized;
            var rot = Quaternion.LookRotation(dir, Vector3.up) * Quaternion.Euler(PitchDown, 0f, 0f);
            cam.transform.SetPositionAndRotation(_socket.TransformPoint(EyeOffsetLocal()), rot);
            cam.fieldOfView = verticalFov;
            cam.nearClipPlane = nearClip;
        }
    }
}
