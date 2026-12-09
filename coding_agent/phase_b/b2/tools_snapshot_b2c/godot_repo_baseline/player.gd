extends Node2D
class_name Player

@export var speed: float = 200.0

func step(dir: Vector2, delta: float) -> void:
	position += dir.normalized() * speed * delta

func _process(delta: float) -> void:
	var dir := Vector2(Input.get_axis("ui_left", "ui_right"), Input.get_axis("ui_up", "ui_down"))
	if dir != Vector2.ZERO:
		step(dir, delta)
