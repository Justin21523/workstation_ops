extends SceneTree
# godot_screenshot helper (lives OUTSIDE the project): instantiate a scene, run N frames, save the root viewport as PNG.
# user args after "--": <scene res:// path or empty = main scene> <frames> <out.png>
var scene_path := ""
var frames := 30
var out := ""
var f := 0

func _initialize() -> void:
	var a := OS.get_cmdline_user_args()
	scene_path = a[0] if a.size() > 0 else ""
	frames = int(a[1]) if a.size() > 1 else 30
	out = a[2] if a.size() > 2 else "/tmp/shot.png"
	if scene_path == "":
		scene_path = str(ProjectSettings.get_setting("application/run/main_scene", ""))
	var res = load(scene_path)
	if res == null or not (res is PackedScene):
		printerr("SHOT_ERROR cannot load scene: ", scene_path)
		quit(2)
		return
	root.add_child(res.instantiate())

func _process(_d: float) -> bool:
	f += 1
	if f >= frames:
		var img := root.get_texture().get_image()
		var rc := img.save_png(out)
		print("SHOT_RENDERER ", RenderingServer.get_video_adapter_name(), " | ", RenderingServer.get_video_adapter_vendor(), " | ", RenderingServer.get_video_adapter_api_version(), " | size=", img.get_size(), " save_rc=", rc)
		quit(0 if rc == OK else 3)
	return false
