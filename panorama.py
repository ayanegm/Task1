from pathlib import Path
import cv2
import numpy as np


class PanoramaGenerator:

  def detectAndDescribe(self, image): #take the image and turn the keypoint and descriptors 
    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
    sift = cv2.SIFT_create()
    kps, features = sift.detectAndCompute(gray, None)
    if kps is None or features is None:
      return np.empty((0, 2), dtype=np.float32), None
    kps = np.float32([kp.pt for kp in kps])
    return (kps, features)

  def matchKeypoints(self, kpsA, kpsB, featuresA, featuresB, ratio, reprojThresh):
    if featuresA is None or featuresB is None or len(kpsA) < 4 or len(kpsB) < 4:
      return None

    matcher = cv2.BFMatcher()
    rawMatches = matcher.knnMatch(featuresA, featuresB, k=2)
#it tries to match the descriptors of A and B 
    matches = []
    for m in rawMatches:
      if len(m) < 2: #skip entires that doesn't have 2 neighbors 
        continue
      m1, m2 = m[0], m[1]
      if m1.distance < ratio * m2.distance:
        matches.append((m1.trainIdx, m1.queryIdx))

    if len(matches) > 4: #if there is is more than candidate matches
      ptsA = np.float32([kpsA[queryIdx] for (_, queryIdx) in matches])
      ptsB = np.float32([kpsB[trainIdx] for (trainIdx, _) in matches])
      (H, status) = cv2.findHomography(ptsA, ptsB, cv2.RANSAC, reprojThresh)
      if H is None:
        return None
      return (matches, H, status)

    return None

  def stitch_pair(self, imageA, imageB, ratio=0.75, reprojThresh=4.0):
    (kpsA, featuresA) = self.detectAndDescribe(imageA) #sxtract keypoints and descpriotrs
    (kpsB, featuresB) = self.detectAndDescribe(imageB)

    M = self.matchKeypoints(
        kpsA, kpsB, featuresA, featuresB, ratio, reprojThresh
    )
    if M is None:
      return None

    (_, H, _) = M

    hA, wA = imageA.shape[:2] #get the hegith and width of the image
    hB, wB = imageB.shape[:2]

    cornersA = np.float32(
        [[0, 0], [0, hA], [wA, hA], [wA, 0]]
    ).reshape(-1, 1, 2)
    warped_cornersA = cv2.perspectiveTransform(cornersA, H)

    cornersB = np.float32(
        [[0, 0], [0, hB], [wB, hB], [wB, 0]]
    ).reshape(-1, 1, 2)

    all_corners = np.concatenate((warped_cornersA, cornersB), axis=0) #combine 8 corners points into 1 array
    [x_min, y_min] = np.int32(np.floor(all_corners.min(axis=0).ravel()))
    [x_max, y_max] = np.int32(np.ceil(all_corners.max(axis=0).ravel()))

    tx = -x_min if x_min < 0 else 0
    ty = -y_min if y_min < 0 else 0
    T = np.array([[1, 0, tx], [0, 1, ty], [0, 0, 1]], dtype=np.float64)

    out_w = int(max(x_max, wB) + tx)
    out_h = int(max(y_max, hB) + ty)

    if out_w <= 0 or out_h <= 0 or out_w > 10000 or out_h > 10000:
      return None

    result = cv2.warpPerspective(imageA, T @ H, (out_w, out_h))

    y_start, y_end = ty, ty + hB
    x_start, x_end = tx, tx + wB
    result[y_start:y_end, x_start:x_end] = imageB

    return result

  def generate_panorama_image( #stitch images into single panorama
      self, images, ratio=0.75, reprojThresh=4.0, showMatches=False
  ):
    if images is None or len(images) < 2:#ensure there is at least 2 images
      return None

    current = images[-1].copy()
    for idx in range(len(images) - 2, -1, -1):
      stitched = self.stitch_pair(
          images[idx], current, ratio=ratio, reprojThresh=reprojThresh
      )
      if stitched is None:
        return None
      current = stitched

    return current

  def drawMatches(self, imageA, imageB, kpsA, kpsB, matches, status):
    (hA, wA) = imageA.shape[:2]
    (hB, wB) = imageB.shape[:2]
    vis = np.zeros((max(hA, hB), wA + wB, 3), dtype="uint8")
    vis[0:hA, 0:wA] = imageA
    vis[0:hB, wA:] = imageB

    for (trainIdx, queryIdx), s in zip(matches, status):
      if s == 1:
        ptA = (int(kpsA[queryIdx][0]), int(kpsA[queryIdx][1]))
        ptB = (int(kpsB[trainIdx][0]) + wA, int(kpsB[trainIdx][1]))
        cv2.line(vis, ptA, ptB, (0, 255, 0), 1)

    return vis


if __name__ == "__main__":
  base_dir = Path(__file__).resolve().parent
  image_paths = [
      base_dir / "first.png",
      base_dir / "second.png",
      base_dir / "third.png",
  ]

  images = []
  for p in image_paths:
    img = cv2.imread(str(p))
    if img is None:
      raise FileNotFoundError(f"Could not load image: {p}")
    images.append(img)

  pano_gen = PanoramaGenerator()
  panorama = pano_gen.generate_panorama_image(
      images, ratio=0.75, reprojThresh=4.0
  )

  if panorama is None:
    print(
        "Could not stitch panorama — check overlap and matching keypoints across"
        " the images."
    )
  else:
    out_path = base_dir / "output_panorama.png"
    cv2.imwrite(str(out_path), panorama)
    print("Saved panorama to:", out_path, "| shape:", panorama.shape)
    cv2.imshow("Panorama", panorama)
    cv2.waitKey(0)
    cv2.destroyAllWindows()

# detectAndDescribe: detect and describe using keypoints and descriptors
# matchKeypoints: it get the matched landmarks between photos and filter out false matches 
# stitch_pair: using transform, it stitch left photo with  right photo 
# generate_panorama_image:  
