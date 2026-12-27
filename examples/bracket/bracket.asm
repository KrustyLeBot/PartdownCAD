partdown 3
assembly "Bracket" {
  use plate = part("plate.part")
  use post = part("post.part")
  joint joint1 = fixed(plate.seat, post.seat)
}
