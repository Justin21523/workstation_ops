extends SceneTree
# Run: godot --headless --path . --script res://tests/run_tests.gd   (exit 1 on any failure)

var failed := 0

func check(name: String, ok: bool) -> void:
	print(("PASS " if ok else "FAIL ") + name)
	if not ok:
		failed += 1

func _init() -> void:
	var score := Score.new()
	check("score starts at 0", score.value == 0)
	score.add(2)
	check("score add 2", score.value == 2)
	score.reset()
	check("score reset", score.value == 0)
	var p := Player.new()
	p.step(Vector2.RIGHT, 0.5)
	check("player moves right", is_equal_approx(p.position.x, 100.0))
	p.free()
	score.free()
	print("RESULT failed=%d" % failed)
	quit(1 if failed > 0 else 0)
